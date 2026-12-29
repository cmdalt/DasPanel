"""Android telefonun depolamasını kablosuz adb üzerinden klasör olarak bağlar,
bildirimlerini listeler, ekran görüntüsünü alır.

Hiçbir dosya kopyalanmaz: çekirdek bir dosyayı istedikçe o parçası telefondan okunur.
Bağlantı salt okunurdur. Telefon ağdan çıkınca klasör kendiliğinden kaldırılır.
"""

import array
import errno
import ipaddress
import json
import os
import re
import shlex
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ADB_PORT = 5037
SERVICE_TYPE = "_adb-tls-connect._tcp"
PAIRING_SERVICE_TYPE = "_adb-tls-pairing._tcp"
STORAGE = "/sdcard"
SEND_DIR = "/sdcard/Download"
SEND_DIRS = ("Download", "Pictures", "Documents", "Music", "Movies")
BLOCK = 1 << 17       # 128 KiB; küçük resim ve ilk okumalar daha hızlı açılır
CACHED_BLOCKS = 32    # açık dosya başına bellekte tutulan parça (4 MiB)
SKIPPABLE = 8         # bu kadar parça ilerisi için yeni akış açılmaz (1 MiB)
TTL = 10              # saniye; ad ve boyutların önbellekte kalma süresi
STATFS_TTL = 30       # saniye; depolama alanı bilgisinin önbellekte kalma süresi
TIMEOUT = 15
TRANSFER_TIMEOUT = 120
MAX_CACHE_ENTRIES = 4096
CHECK_INTERVAL = 15
MAX_FAILURES = 3

SYNC_HEAD = struct.Struct("<4sI")
SYNC_DATA_MAX = 65536
PROGRESS_STEP = 256 * 1024


class PhoneError(Exception):
    """Kullanıcıya gösterilecek hata."""


# adb sunucusu

def _read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise ConnectionError("adb bağlantısı kapandı")
        data += part
    return bytes(data)


def _request(sock, text):
    data = text.encode()
    sock.sendall(b"%04x" % len(data) + data)
    status = _read_exact(sock, 4)
    if status != b"OKAY":
        size = int(_read_exact(sock, 4), 16)
        raise ConnectionError(_read_exact(sock, size).decode(errors="replace"))


def _server(timeout=TIMEOUT):
    return socket.create_connection(("127.0.0.1", ADB_PORT), timeout=timeout)


def host_query(text):
    with _server() as sock:
        _request(sock, text)
        return _read_exact(sock, int(_read_exact(sock, 4), 16)).decode(errors="replace")


def open_service(serial, service, timeout=TIMEOUT):
    sock = _server(timeout=timeout)
    try:
        _request(sock, f"host:transport:{serial}")
        _request(sock, service)
    except BaseException:
        sock.close()
        raise
    return sock


def is_online(serial):
    try:
        return host_query(f"host-serial:{serial}:get-state") == "device"
    except OSError:
        return False


def resolve(service, service_type=SERVICE_TYPE):
    """Avahi'nin gördüğü telefonun güncel adresi; bağlantı noktası sık değişir."""
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        reply = bus.call_sync(
            "org.freedesktop.Avahi", "/", "org.freedesktop.Avahi.Server", "ResolveService",
            GLib.Variant("(iisssiu)", (-1, 0, service, service_type, "local", 0, 0)),
            None, Gio.DBusCallFlags.NONE, 8000, None).unpack()
    except GLib.Error as error:
        raise PhoneError("Telefon ağda bulunamadı. Kablosuz hata ayıklama açık mı?") from error
    return f"{reply[7]}:{reply[8]}"


def _start_server():
    try:
        with socket.create_connection(("127.0.0.1", ADB_PORT), timeout=2):
            return
    except OSError:
        pass
    try:
        subprocess.run(["adb", "start-server"], check=True, timeout=20,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    except FileNotFoundError as error:
        raise PhoneError("adb kurulu değil.") from error
    except subprocess.SubprocessError as error:
        raise PhoneError("adb başlatılamadı.") from error


def _connect_to(serial):
    if is_online(serial):
        return serial
    # Kopmuş ama listede kalmış bağlantı, kaldırılmadan yenilenmeyebilir.
    for command in ("disconnect", "connect"):
        try:
            host_query(f"host:{command}:{serial}")
        except OSError:
            pass
    for _ in range(10):
        if is_online(serial):
            return serial
        time.sleep(0.3)
    raise PhoneError("Telefona bağlanılamadı. Adres değişmiş ya da bu bilgisayar "
                     "telefonla eşleştirilmemiş olabilir.")


def connect(service):
    """Elle girilmiş adres varsa önce o denenir, olmazsa telefon ağda aranır."""
    _start_server()
    saved = _address_file(service)
    try:
        address = parse_address(saved.read_text())
    except (OSError, ValueError, PhoneError):
        return _connect_to(resolve(service))
    try:
        return _connect_to(address)
    except PhoneError:
        serial = _connect_to(resolve(service))
    saved.unlink(missing_ok=True)   # telefon başka adreste bulundu
    return serial


# Elle bağlanma

def parse_address(text):
    """Telefonda yazan "IP:bağlantı noktası"; başında "adb connect" de olabilir."""
    host, _, port = re.sub(r"^\s*adb\s+connect\s+", "", text).strip().partition(":")
    try:
        host = ipaddress.IPv4Address(host.strip())
        port = int(port) if re.fullmatch(r"\s*[0-9]{1,5}\s*", port) else 0
    except ValueError:
        port = 0
    if not 0 < port < 65536:
        raise PhoneError("Adresi telefonda yazdığı gibi girin. Örnek: 192.168.1.20:37903")
    return f"{host}:{port}"


def _address_file(service):
    return mount_point(service).parent / "address"


def _label_file(service):
    return mount_point(service).parent / "label"


def parse_pair_code(text):
    """Kablosuz eşleştirme ekranında görünen 6 haneli kod."""
    code = re.sub(r"[\s-]+", "", text)
    if not re.fullmatch(r"[0-9]{6}", code):
        raise PhoneError("Eşleştirme kodu 6 rakamdan oluşmalıdır.")
    return code


def pair(target, code):
    """Verilen adres veya Avahi eşleştirme servisiyle kablosuz eşleştirir."""
    code = parse_pair_code(code)
    target = target.strip()
    if ":" in target:
        address = parse_address(target)
    elif target:
        address = resolve(target, PAIRING_SERVICE_TYPE)
    else:
        raise PhoneError("Eşleştirme adresini girin. Örnek: 192.168.1.20:41235")
    _start_server()
    try:
        reply = host_query(f"host:pair:{code}:{address}").strip()
    except OSError as error:
        raise PhoneError("Eşleştirme isteği gönderilemedi.") from error
    if not reply.startswith("Successfully paired"):
        lowered = reply.lower()
        if "wrong password" in lowered or "dropped" in lowered:
            raise PhoneError("Eşleştirme kodu yanlış veya bağlantı kesildi.")
        raise PhoneError(f"Eşleştirme başarısız: {reply}" if reply else "Eşleştirme başarısız.")
    return address


def print_paired(target, code):
    try:
        print(pair(target, code))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def read_device_label(serial):
    """Telefonun okunabilir model/pazar adını döndürür; okunamazsa boş metin."""
    data = bytearray()
    with open_service(serial, "exec:getprop ro.product.marketname; "
                              "getprop ro.product.vendor.marketname; "
                              "getprop ro.product.model") as sock:
        while part := sock.recv(4096):
            data += part
    for line in data.decode(errors="replace").splitlines():
        cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", line).strip()
        if cleaned:
            return cleaned[:40]
    return ""


def _save_label(service, serial):
    try:
        text = read_device_label(serial)
        if not text:
            return
        path = _label_file(service)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(text)
    except OSError:
        pass


def label(service):
    """Önbellekteki veya telefondan okunan cihaz adı."""
    saved = _label_file(service)
    try:
        cached = saved.read_text().strip()
        if cached:
            return cached
    except OSError:
        pass
    serial = connect(service)
    text = read_device_label(serial)
    if text:
        try:
            saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            saved.write_text(text)
        except OSError:
            pass
    return text


def print_label(service):
    try:
        print(label(service))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def print_address(service):
    try:
        print(connect(service))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def disconnect(service):
    """Klasörü kaldırır, kayıtlı adresi siler ve adb bağlantısını kapatır."""
    unmount(mount_point(service))
    saved = _address_file(service)
    address = None
    try:
        address = parse_address(saved.read_text())
    except (OSError, ValueError, PhoneError):
        pass
    saved.unlink(missing_ok=True)
    if not address:
        try:
            address = resolve(service)
        except PhoneError:
            address = None
    if address:
        try:
            host_query(f"host:disconnect:{address}")
        except OSError:
            pass


def print_disconnect(service):
    disconnect(service)
    return 0


def connect_address(text, known):
    """Verilen adrese bağlanır; telefonun ağdaki adını, bilinmiyorsa seri numaralısını verir."""
    address = parse_address(text)
    _start_server()
    was_online = is_online(address)
    _connect_to(address)
    data = bytearray()
    with open_service(address, "exec:getprop ro.serialno") as sock:
        while part := sock.recv(4096):
            data += part
    serial = data.decode(errors="replace").strip()
    if not re.fullmatch(r"[\w.]+", serial, re.A):
        raise PhoneError("Telefonun seri numarası okunamadı.")
    name = next((name for name in known if name.startswith(f"adb-{serial}-")), f"adb-{serial}")
    saved = _address_file(name)
    saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    saved.write_text(address)
    _save_label(name, address)
    if not was_online:
        unmount(mount_point(name))   # kopan bağlantının klasörü artık yanıt vermez
    return name


def print_connected(text, known):
    try:
        print(connect_address(text, known))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


# Telefondaki dosyalar

STAT = struct.Struct("<4sIQQIIIIQqqq")
ENTRY = struct.Struct("<4sIQQIIIIQqqqI")


class Info:
    def __init__(self, mode, size, mtime):
        self.is_dir = stat.S_ISDIR(mode)
        self.size = 0 if self.is_dir else size
        self.mtime = max(0, mtime)


class _SyncRecvStream:
    """ADB sync: RECV akışını ham bayt akışı gibi okur; telefonda kabuk açmaz."""

    def __init__(self, sock):
        self._sock = sock
        self._left = 0
        self._eof = False

    def recv(self, size):
        if self._eof or size <= 0:
            return b""
        while self._left == 0:
            tag, length = SYNC_HEAD.unpack(_read_exact(self._sock, SYNC_HEAD.size))
            if tag == b"DATA":
                self._left = length
            elif tag == b"DONE":
                self._eof = True
                return b""
            elif tag == b"FAIL":
                message = _read_exact(self._sock, length).decode(errors="replace")
                raise OSError(errno.EIO, message or "okunamadı")
            else:
                raise OSError(errno.EIO, "beklenmeyen sync yanıtı")
        part = self._sock.recv(min(size, self._left))
        if not part:
            raise ConnectionError("adb bağlantısı kapandı")
        self._left -= len(part)
        return part

    def close(self):
        self._sock.close()


class Phone:
    def __init__(self, serial):
        self.serial = serial
        self._lock = threading.Lock()
        self._sync = None

    def _ask(self, command, path, read):
        """Tek bir eşitleme bağlantısı kullanılır; kopmuşsa bir kez yenilenir."""
        data = path.encode(errors="surrogateescape")
        with self._lock:
            for retry in (True, False):
                try:
                    if self._sync is None:
                        self._sync = open_service(self.serial, "sync:")
                    self._sync.sendall(command + struct.pack("<I", len(data)) + data)
                    return read(self._sync)
                except OSError as error:
                    if self._sync is not None:
                        self._sync.close()
                        self._sync = None
                    if not retry or isinstance(error, TimeoutError):
                        raise OSError(errno.EIO, "telefon yanıt vermiyor") from error

    def stat(self, path):
        def read(sock):
            return STAT.unpack(_read_exact(sock, STAT.size))
        reply = self._ask(b"STA2", path, read)
        if reply[1]:
            raise OSError(errno.ENOENT, "yok")
        return Info(reply[4], reply[8], reply[10])

    def listdir(self, path):
        def read(sock):
            entries = {}
            while True:
                reply = ENTRY.unpack(_read_exact(sock, ENTRY.size))
                if reply[0] == b"DONE":
                    return entries
                name = _read_exact(sock, reply[12]).decode(errors="surrogateescape")
                mode = reply[4]
                if not reply[1] and name not in (".", "..") and (
                        stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    entries[name] = Info(mode, reply[8], reply[10])
        return self._ask(b"LIS2", path + "/", read)

    def stream(self, path, block):
        if block == 0:
            data = path.encode(errors="surrogateescape")
            sock = open_service(self.serial, "sync:")
            if hasattr(sock, "settimeout"):
                sock.settimeout(TRANSFER_TIMEOUT)
            try:
                sock.sendall(b"RECV" + struct.pack("<I", len(data)) + data)
            except BaseException:
                sock.close()
                raise
            return _SyncRecvStream(sock)
        # Hata metni içeriğe karışmasın diye stderr atılır.
        command = f"dd if={shlex.quote(path)} bs={BLOCK} skip={block} 2>/dev/null"
        sock = open_service(self.serial, "exec:" + command)
        if hasattr(sock, "settimeout"):
            sock.settimeout(TRANSFER_TIMEOUT)
        return sock

    def statfs(self, path=STORAGE):
        """Depolama alanını 4096 baytlık bloklar olarak verir: (toplam, boş, kullanılabilir)."""
        data = bytearray()
        with open_service(self.serial, f"exec:df -Pk {shlex.quote(path)} 2>/dev/null") as sock:
            while part := sock.recv(4096):
                data += part
        match = re.search(r"(\d+)\s+(\d+)\s+(\d+)\s+\d+%", data.decode(errors="replace"))
        if not match:
            return (0, 0, 0)
        total_kb, _used_kb, avail_kb = (int(value) for value in match.groups())
        return (total_kb // 4, avail_kb // 4, avail_kb // 4)

    def _unique_remote_path(self, remote_dir, local):
        candidate = f"{remote_dir}/{local.name}"
        try:
            self.stat(candidate)
        except OSError as error:
            if error.errno == errno.ENOENT:
                return candidate
            raise
        for index in range(1, 1000):
            candidate = f"{remote_dir}/{local.stem} ({index}){local.suffix}"
            try:
                self.stat(candidate)
            except OSError as error:
                if error.errno == errno.ENOENT:
                    return candidate
                raise
        raise PhoneError(f"Aynı isimde çok fazla dosya var: {local.name}")

    def send(self, local_path, remote_dir=SEND_DIR, on_progress=None):
        """Yerel dosyayı telefona sync: SEND ile kopyalar ve Medya Deposu'nu bilgilendirir."""
        local = Path(local_path)
        if not local.is_file():
            raise PhoneError(f"Dosya bulunamadı: {local.name}")
        remote_path = self._unique_remote_path(remote_dir, local)
        file_stat = local.stat()
        total = file_stat.st_size
        sent = 0
        spec = f"{remote_path},{stat.S_IFREG | 0o644}".encode(errors="surrogateescape")
        with open_service(self.serial, "sync:") as sock:
            if hasattr(sock, "settimeout"):
                sock.settimeout(TRANSFER_TIMEOUT)
            sock.sendall(b"SEND" + struct.pack("<I", len(spec)) + spec)
            with local.open("rb") as handle:
                while chunk := handle.read(SYNC_DATA_MAX):
                    sock.sendall(b"DATA" + struct.pack("<I", len(chunk)) + chunk)
                    sent += len(chunk)
                    if on_progress:
                        on_progress(sent, total)
            mtime = int(file_stat.st_mtime) & 0xFFFFFFFF
            sock.sendall(b"DONE" + struct.pack("<I", mtime))
            tag, length = SYNC_HEAD.unpack(_read_exact(sock, SYNC_HEAD.size))
            if tag == b"FAIL":
                message = _read_exact(sock, length).decode(errors="replace")
                raise PhoneError(message or "Dosya gönderilemedi.")
            if tag != b"OKAY":
                raise PhoneError("Dosya gönderilemedi.")
        if on_progress and sent == 0:
            on_progress(0, total)
        scan_cmd = (
            f"content call --uri content://media --method scan_file --arg {shlex.quote(remote_path)} "
            f">/dev/null 2>&1 || am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
            f"-d {shlex.quote('file://' + remote_path)} >/dev/null 2>&1"
        )
        try:
            with open_service(self.serial, "exec:" + scan_cmd) as sock:
                while sock.recv(4096):
                    pass
        except OSError:
            pass
        return remote_path


class RemoteFile:
    """Dosyayı parça parça okur; art arda okumalar aynı akıştan gelir."""

    def __init__(self, phone, path, size):
        self._phone = phone
        self._path = path
        self._size = size
        self._lock = threading.Lock()
        self._blocks = OrderedDict()
        self._stream = None
        self._next = 0

    def read(self, offset, size):
        end = min(offset + size, self._size)
        data = bytearray()
        with self._lock:
            while offset < end:
                index, start = divmod(offset, BLOCK)
                part = self._block(index)[start:start + end - offset]
                data += part
                offset += len(part)
        return bytes(data)

    def _block(self, index):
        if index in self._blocks:
            self._blocks.move_to_end(index)
            return self._blocks[index]
        for retry in (True, False):
            try:
                if self._stream is None or not 0 <= index - self._next <= SKIPPABLE:
                    self._drop_stream()
                    self._stream = self._phone.stream(self._path, index)
                    self._next = index
                while self._next <= index:
                    length = min(BLOCK, self._size - self._next * BLOCK)
                    self._blocks[self._next] = _read_exact(self._stream, length)
                    self._next += 1
                    if len(self._blocks) > CACHED_BLOCKS:
                        self._blocks.popitem(last=False)
                return self._blocks[index]
            except OSError as error:
                self._drop_stream()
                if not retry or isinstance(error, TimeoutError):
                    raise OSError(errno.EIO, "okunamadı") from error

    def _drop_stream(self):
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def close(self):
        with self._lock:
            self._drop_stream()
            self._blocks.clear()


# FUSE: çekirdeğin /dev/fuse iletişim kuralı (linux/fuse.h), yalnızca okuma işlemleri

LOOKUP, FORGET, GETATTR = 1, 2, 3
OPEN, READ, STATFS, RELEASE = 14, 15, 17, 18
FLUSH, INIT, OPENDIR, READDIR, RELEASEDIR = 25, 26, 27, 28, 29
INTERRUPT, DESTROY, BATCH_FORGET = 36, 38, 42

IN_HEADER = struct.Struct("<IIQQIIII")
OUT_HEADER = struct.Struct("<IiQ")
ATTR = struct.Struct("<6Q10I")
DIRENT = struct.Struct("<QQII")
READ_IN = struct.Struct("<QQI")
BUFFER = (1 << 17) + 4096


class FileSystem:
    def __init__(self, fd, phone, root=STORAGE):
        self._fd = fd
        self._phone = phone
        self._root = root
        self._lock = threading.Lock()
        self._paths = {1: ""}
        self._ids = {"": 1}
        self._lookups = {1: 1}
        self._next_node = 1
        self._infos = OrderedDict()
        self._statfs_cache = None
        self._handles = {}
        self._last_handle = 0
        self._uid, self._gid = os.getuid(), os.getgid()
        self._calls = {
            LOOKUP: self._lookup, GETATTR: self._getattr, OPEN: self._open, READ: self._read,
            STATFS: self._statfs, RELEASE: self._release, FLUSH: lambda *_: b"",
            OPENDIR: self._opendir, READDIR: self._readdir, RELEASEDIR: self._release,
        }

    def serve(self):
        with ThreadPoolExecutor(8) as pool:
            while True:
                try:
                    data = os.read(self._fd, BUFFER)
                except OSError as error:
                    if error.errno in (errno.EINTR, errno.EAGAIN, errno.ENOENT):
                        continue
                    if error.errno == errno.ENODEV:   # klasör kaldırıldı
                        return
                    raise
                if not data:
                    return
                _, opcode, unique, node, *_ = IN_HEADER.unpack_from(data)
                body = data[IN_HEADER.size:]
                if opcode == INTERRUPT:
                    continue
                if opcode == FORGET:
                    if len(body) >= 8:
                        nlookup, = struct.unpack_from("<Q", body)
                        self._forget(node, nlookup)
                    continue
                if opcode == BATCH_FORGET:
                    if len(body) >= 8:
                        count, = struct.unpack_from("<I", body)
                        offset = 8
                        for _ in range(count):
                            if offset + 16 > len(body):
                                break
                            entry_node, nlookup = struct.unpack_from("<QQ", body, offset)
                            self._forget(entry_node, nlookup)
                            offset += 16
                    continue
                if opcode == INIT:
                    self._reply(unique, self._init(body))
                elif opcode == DESTROY:
                    self._reply(unique)
                else:
                    pool.submit(self._handle, opcode, unique, node, body)

    def _forget(self, node, nlookup):
        if node == 1 or nlookup <= 0:
            return
        with self._lock:
            current = self._lookups.get(node)
            if current is None:
                return
            remaining = current - nlookup
            if remaining > 0:
                self._lookups[node] = remaining
                return
            self._lookups.pop(node, None)
            path = self._paths.get(node)
            if path is None:
                return
            in_use = any(
                isinstance(value, list) and any(entry[0] == node for entry in value)
                for value in self._handles.values()
            )
            if in_use:
                return
            self._paths.pop(node, None)
            self._ids.pop(path, None)
            self._infos.pop(path, None)

    def _handle(self, opcode, unique, node, body):
        call = self._calls.get(opcode)
        if call is None:
            self._reply(unique, error=errno.ENOSYS)
            return
        try:
            self._reply(unique, call(node, body))
        except OSError as error:
            self._reply(unique, error=error.errno or errno.EIO)
        except Exception:   # yanıtsız kalan istek Dosyalar'ı dondurur
            self._reply(unique, error=errno.EIO)

    def _reply(self, unique, data=b"", error=0):
        try:
            os.write(self._fd, OUT_HEADER.pack(OUT_HEADER.size + len(data), -error, unique) + data)
        except OSError:
            pass   # istek iptal edilmiş ya da klasör kaldırılmış

    @staticmethod
    def _init(body):
        _major, minor, readahead, _flags = struct.unpack_from("<4I", body)
        return struct.pack("<4IHHIIHHI7I", 7, min(minor, 31), readahead, 0,
                           16, 12, 4096, 1, 0, 0, 0, *[0] * 7)

    def _cache_info(self, path, expires, info):
        with self._lock:
            self._infos[path] = (expires, info)
            self._infos.move_to_end(path)
            while len(self._infos) > MAX_CACHE_ENTRIES:
                self._infos.popitem(last=False)

    def _node(self, path):
        with self._lock:
            node = self._ids.get(path)
            if node is None:
                self._next_node += 1
                node = self._next_node
                self._ids[path] = node
                self._paths[node] = path
            return node

    def _info(self, path):
        with self._lock:
            cached = self._infos.get(path)
            if cached and cached[0] > time.monotonic():
                self._infos.move_to_end(path)
                return cached[1]
        info = self._phone.stat(self._root + path)
        self._cache_info(path, time.monotonic() + TTL, info)
        return info

    def _attr(self, node, info):
        mode = stat.S_IFDIR | 0o500 if info.is_dir else stat.S_IFREG | 0o400
        times = [info.mtime] * 3
        return ATTR.pack(node, info.size, (info.size + 511) // 512, *times, 0, 0, 0,
                         mode, 2 if info.is_dir else 1, self._uid, self._gid, 0, 4096, 0)

    def _lookup(self, node, body):
        name = os.fsdecode(body.split(b"\0", 1)[0])
        with self._lock:
            parent = self._paths[node]
        path = f"{parent}/{name}"
        info = self._info(path)
        node = self._node(path)
        with self._lock:
            self._lookups[node] = self._lookups.get(node, 0) + 1
        return struct.pack("<4QII", node, 0, TTL, TTL, 0, 0) + self._attr(node, info)

    def _getattr(self, node, _body):
        with self._lock:
            path = self._paths[node]
        return struct.pack("<QII", TTL, 0, 0) + self._attr(node, self._info(path))

    def _add_handle(self, value):
        with self._lock:
            self._last_handle += 1
            self._handles[self._last_handle] = value
            return struct.pack("<QII", self._last_handle, 0, 0)

    def _open(self, node, body):
        if struct.unpack_from("<I", body)[0] & os.O_ACCMODE != os.O_RDONLY:
            raise OSError(errno.EROFS, "salt okunur")
        with self._lock:
            path = self._paths[node]
        return self._add_handle(RemoteFile(self._phone, self._root + path, self._info(path).size))

    def _read(self, _node, body):
        handle, offset, size = READ_IN.unpack_from(body)
        return self._handles[handle].read(offset, size)

    def _release(self, _node, body):
        with self._lock:
            value = self._handles.pop(struct.unpack_from("<Q", body)[0], None)
        if isinstance(value, RemoteFile):
            value.close()
        return b""

    def _opendir(self, node, _body):
        with self._lock:
            path = self._paths[node]
        entries = self._phone.listdir(self._root + path)
        expires = time.monotonic() + TTL
        listing = [(node, ".", True), (node, "..", True)]
        for name, info in entries.items():
            child = f"{path}/{name}"
            self._cache_info(child, expires, info)
            listing.append((self._node(child), name, info.is_dir))
        return self._add_handle(listing)

    def _readdir(self, _node, body):
        handle, offset, size = READ_IN.unpack_from(body)
        data = bytearray()
        for index, (node, name, is_dir) in enumerate(self._handles[handle][offset:], offset + 1):
            name = os.fsencode(name)
            record = DIRENT.pack(node, index, len(name), 4 if is_dir else 8) + name
            record += b"\0" * (-len(record) % 8)
            if len(data) + len(record) > size:
                break
            data += record
        return bytes(data)

    def _statfs(self, _node, _body):
        now = time.monotonic()
        if self._statfs_cache and self._statfs_cache[0] > now:
            blocks, bfree, bavail = self._statfs_cache[1]
        else:
            try:
                values = self._phone.statfs(self._root) if hasattr(self._phone, "statfs") else (0, 0, 0)
            except OSError:
                values = (0, 0, 0)
            blocks, bfree, bavail = values
            self._statfs_cache = (now + STATFS_TTL, values)
        return struct.pack("<5Q4I6I", blocks, bfree, bavail, 0, 0, 4096, 255, 4096, 0, *[0] * 6)


# Bildirimler

RECORD = re.compile(r"^    NotificationRecord\(\w+: pkg=(\S+)(?:.* key=(.*?): Notification\()?")
# Metin birden çok satıra yayılabilir; bir sonraki alana kadar sürer.
EXTRA = re.compile(r"^ {16}(android\.\w+)=(?:\w*String\w*|CharSequence) \((.*?)\)"
                   r"(?=\n {16}[\w.]+=|\n {12}\}|\Z)", re.M | re.S)
FIELD = re.compile(r"^ +(flags|groupKey|when|mCreationTimeMs)=(.*)$", re.M)
LIST_START = "  Notification List:"
# Hiç bildirim yokken liste başlığı yazılmaz; yanıtın geçerli olduğu bunlardan anlaşılır.
DUMP_PARTS = ("Current Notification Manager state:", "\n  mArchive=")
# Bekleyen ve arşivlenen bildirimler de aynı biçimde yazılır; onlar gösterilmez.
LIST_END = re.compile(r"^  (mArchive=|mMaxPackageEnqueueRate=|Snoozed notifications:|"
                      r"Enqueued Notification List:)")
APP_NAMES = {
    "android": "Android sistemi",
    "com.android.systemui": "Sistem arayüzü",
    "com.google.android.gm": "Gmail",
    "com.google.android.apps.docs": "Google Drive",
    "com.google.android.apps.messaging": "Mesajlar",
    "com.google.android.dialer": "Telefon",
    "com.samsung.android.dialer": "Telefon",
    "com.samsung.android.messaging": "Mesajlar",
    "com.google.android.calendar": "Google Takvim",
    "com.samsung.android.calendar": "Takvim",
    "com.facebook.katana": "Facebook",
    "com.facebook.orca": "Messenger",
    "com.android.vending": "Google Play",
    "org.telegram.messenger": "Telegram",
    "org.thoughtcrime.securesms": "Signal",
    "com.whatsapp": "WhatsApp",
    "com.whatsapp.w4b": "WhatsApp Business",
    "com.instagram.android": "Instagram",
    "com.google.android.youtube": "YouTube",
    "com.twitter.android": "X",
    "com.spotify.music": "Spotify",
    "com.discord": "Discord",
    "com.slack": "Slack",
    "com.microsoft.teams": "Teams",
    "com.linkedin.android": "LinkedIn",
    "com.snapchat.android": "Snapchat",
    "com.zhiliaoapp.musically": "TikTok",
    "com.reddit.frontpage": "Reddit",
    "com.pinterest": "Pinterest",
    "com.google.android.apps.photos": "Google Fotoğraflar",
    "com.google.android.apps.maps": "Google Haritalar",
    "com.google.android.keep": "Google Keep",
    "com.android.chrome": "Chrome",
    "org.mozilla.firefox": "Firefox",
    "com.brave.browser": "Brave",
    "com.viber.voip": "Viber",
    "com.turkcell.bip": "BiP",
    "com.getir": "Getir",
    "com.trendyol.trendyol": "Trendyol",
    "com.yemeksepeti.android": "Yemeksepeti",
    "tr.gov.turkiye.edevlet.kapisi": "e-Devlet",
}
GENERIC_PARTS = {"android", "app", "apps", "mobile", "client", "messenger", "main"}
CALL_PACKAGES = {
    "com.google.android.dialer",
    "com.samsung.android.dialer",
    "com.android.dialer",
    "com.android.incallui",
    "com.android.server.telecom",
}
CATEGORY = re.compile(r"\b(?:category|cat)=([A-Za-z0-9_]+)")
OTP_KEYWORDS = re.compile(
    r"(?i)\b(?:kod\w*|do[ğg]rulama|[şs]ifre\w*|onay\w*|giri[şs]\w*|tek\s+kullan[ıi]ml[ıi]k|"
    r"otp|code|verification|verify|passcode|2fa|auth\w*|security|login|pin|token)\b"
)
OTP_CANDIDATE = re.compile(
    r"(?<![A-Za-z0-9+:/])(?<![0-9]\-)(?<![0-9]\.)([0-9]{4,8}|[0-9]{3}[\s\-][0-9]{3}|[0-9]{4}[\s\-][0-9]{4})"
    r"(?![A-Za-z0-9:/\-])(?!\.[0-9])"
)
CURRENCY_AFTER = re.compile(r"^\s*(?:TL|TRY|EUR|USD|GBP|CHF|₺|€|\$|£|%)\b", re.I)
CURRENCY_BEFORE = re.compile(r"(?:₺|€|\$|£)\s*$")


def extract_otp(title, text):
    """OTP / doğrulama kodu içeren bildirimlerden 4–8 haneli kodu ayıklar."""
    combined = f"{title or ''}\n{text or ''}".strip()
    if not combined or not OTP_KEYWORDS.search(combined):
        return ""
    candidates = []
    for match in OTP_CANDIDATE.finditer(combined):
        raw = match.group(1)
        start, end = match.span(1)
        if CURRENCY_AFTER.match(combined[end:]) or CURRENCY_BEFORE.search(combined[:start]):
            continue
        digits = re.sub(r"\D", "", raw)
        if not 4 <= len(digits) <= 8:
            continue
        # 6 haneli kodlara öncelik verilir; 4 haneli yıl benzeri sayılar son sırada tutulur.
        is_year = len(digits) == 4 and digits[:2] in ("19", "20")
        score = (0 if len(digits) == 6 else (1 if 5 <= len(digits) <= 8 else (3 if is_year else 2)), start)
        candidates.append((score, digits))
    if not candidates:
        return ""
    candidates.sort()
    return candidates[0][1]


def app_name(package):
    """Uygulamanın görünen adı adb'den okunamaz; bilinmiyorsa paket adından türetilir."""
    if package in APP_NAMES:
        return APP_NAMES[package]
    parts = package.split(".")
    useful = [part for part in parts[1:] if part.lower() not in GENERIC_PARTS] or parts
    return useful[-1].replace("_", " ").capitalize()


def parse_notifications(dump, *, rich=False):
    records, current, listing = [], None, False
    for line in dump.splitlines():
        if not listing:
            listing = line == LIST_START
        elif LIST_END.match(line):
            break
        elif match := RECORD.match(line):
            current = (match[1], match[2] or match[1], [line])
            records.append(current)
        elif current:
            current[2].append(line)

    found = []
    for package, key, lines in records:
        body = "\n".join(lines)
        fields = {}
        for name, value in FIELD.findall(body):
            fields.setdefault(name, value)
        extras = dict(EXTRA.findall(body))
        times = [int(match[0]) for name in ("when", "mCreationTimeMs")
                 if (match := re.match(r"\d+", fields.get(name, "")))]
        flags = fields.get("flags", "").split("|")
        cat_match = CATEGORY.search(body)
        category = cat_match[1] if cat_match else ""
        is_call = category == "call" and (
            "INSISTENT" in flags or "FULL_SCREEN_INTENT" in flags or package in CALL_PACKAGES
        )
        # Müzik çalar, indirme çubuğu ve "hata ayıklama açık" gibi kalıcı olanlar atlanır.
        if "ONGOING_EVENT" in flags and not is_call:
            continue
        title = extras.get("android.title", "").strip()
        text = (extras.get("android.text") or extras.get("android.bigText", "")).strip()
        found.append({
            "key": key,
            "package": package,
            "app": app_name(package),
            "title": title,
            "text": text,
            "time": next(filter(None, times), 0),
            "group": fields.get("groupKey"),
            "once": "ONLY_ALERT_ONCE" in flags,
            "summary": "GROUP_SUMMARY" in flags,
            "otp": extract_otp(title, text) if rich else "",
            "call": is_call,
        })

    # Grubun özeti, içindeki bildirimler zaten görünüyorsa yinelenmez.
    groups = {item["group"] for item in found if not item["summary"]}
    keys = ("key", "app", "title", "text", "time", "once")
    if rich:
        keys = (*keys, "package", "otp", "call")
    shown = [{key: item[key] for key in keys} for item in found
             if (item["title"] or item["text"])
             and not (item["summary"] and item["group"] in groups)]
    return sorted(shown, key=lambda item: -item["time"])


def notifications(service, *, rich=True):
    data = bytearray()
    with open_service(connect(service), "exec:dumpsys notification --noredact") as sock:
        while part := sock.recv(1 << 16):
            data += part
    dump = data.decode(errors="replace")
    if LIST_START not in dump and not all(part in dump for part in DUMP_PARTS):
        raise PhoneError("Telefon bildirimleri vermedi.")
    return parse_notifications(dump, rich=rich)


def print_notifications(service):
    try:
        print(json.dumps(notifications(service, rich=True)))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


# Cihaz durumu ve sürekli bildirim izleyici

def _parse_battery(text):
    level_match = re.search(r"^\s*level:\s*(\d+)\s*$", text, re.M)
    battery = int(level_match[1]) if level_match else None
    charging = bool(
        re.search(r"^\s*(?:AC|USB|Wireless)\s+powered:\s*true\s*$", text, re.M | re.I)
        or re.search(r"^\s*status:\s*(?:2|5)\b", text, re.M)
    )
    return battery, charging


def _parse_awake(text):
    return not any(token in text for token in ("mWakefulness=Asleep", "mWakefulness=Dozing", "state=OFF"))


def _parse_df_bytes(text):
    match = re.search(r"(\d+)\s+(\d+)\s+(\d+)\s+\d+%", text)
    if not match:
        return None, None
    total_kb, _used_kb, avail_kb = (int(value) for value in match.groups())
    return total_kb * 1024, avail_kb * 1024


def parse_status(output):
    bat_part, _, rest = output.partition("---DF---")
    df_part, _, pwr_part = rest.partition("---PWR---")
    battery, charging = _parse_battery(bat_part)
    total_bytes, avail_bytes = _parse_df_bytes(df_part)
    return {
        "battery": battery,
        "charging": charging,
        "storage_total_bytes": total_bytes,
        "storage_avail_bytes": avail_bytes,
        "awake": _parse_awake(pwr_part),
    }


def status(service):
    cmd = (
        "exec:dumpsys battery; echo '---DF---'; df -Pk /sdcard 2>/dev/null; "
        "echo '---PWR---'; dumpsys power | grep -E 'mWakefulness=|Display Power:'"
    )
    data = bytearray()
    with open_service(connect(service), cmd) as sock:
        while part := sock.recv(1 << 14):
            data += part
    return parse_status(data.decode(errors="replace"))


def print_status(service):
    try:
        print(json.dumps(status(service)))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def watch_notifications(service, interval=10):
    """Tek süreçte bildirim, pil ve ekran durumunu uyarlanabilir aralıkla izler."""
    interval = max(5, min(60, int(interval)))
    stop = threading.Event()
    prev_term = signal.getsignal(signal.SIGTERM)
    prev_int = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    cmd = (
        "exec:dumpsys notification --noredact; echo '---BAT---'; dumpsys battery; "
        "echo '---PWR---'; dumpsys power | grep -E 'mWakefulness=|Display Power:'"
    )
    serial = None
    last_sig = None
    idle_polls = 0
    try:
        while not stop.is_set():
            try:
                if not serial or not is_online(serial):
                    serial = connect(service)
                data = bytearray()
                with open_service(serial, cmd) as sock:
                    while part := sock.recv(1 << 16):
                        data += part
                output = data.decode(errors="replace")
                notif_part, _, rest = output.partition("---BAT---")
                bat_part, _, pwr_part = rest.partition("---PWR---")
                if LIST_START not in notif_part and not all(part in notif_part for part in DUMP_PARTS):
                    raise PhoneError("Telefon bildirimleri vermedi.")
                items = parse_notifications(notif_part, rich=True)
                battery, charging = _parse_battery(bat_part)
                awake = _parse_awake(pwr_part)
                sig = json.dumps([items, battery, charging], sort_keys=True, ensure_ascii=False)
                changed = sig != last_sig
                if changed:
                    last_sig = sig
                    idle_polls = 0
                    payload = {
                        "type": "update",
                        "notifications": items,
                        "battery": battery,
                        "charging": charging,
                        "awake": awake,
                    }
                    print(json.dumps(payload, ensure_ascii=False), flush=True)
                else:
                    idle_polls += 1
                if not awake or idle_polls >= 6:
                    sleep_for = min(max(interval * 3, 20), 30)
                else:
                    sleep_for = interval
            except (PhoneError, OSError) as error:
                serial = None
                idle_polls = 0
                print(json.dumps({"type": "error", "message": str(error)}, ensure_ascii=False), flush=True)
                sleep_for = min(max(interval, 10), 20)
            stop.wait(sleep_for)
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        signal.signal(signal.SIGINT, prev_int)
    return 0


# Hızlı uzaktan eylemler

CONTROL_COMMANDS = {
    "wake": "input keyevent KEYCODE_WAKEUP",
    "sleep": "input keyevent KEYCODE_SLEEP",
    "play-pause": "input keyevent KEYCODE_MEDIA_PLAY_PAUSE",
    "next": "input keyevent KEYCODE_MEDIA_NEXT",
    "prev": "input keyevent KEYCODE_MEDIA_PREVIOUS",
    "vol-up": "input keyevent KEYCODE_VOLUME_UP",
    "vol-down": "input keyevent KEYCODE_VOLUME_DOWN",
    "vol-mute": "input keyevent KEYCODE_VOLUME_MUTE",
    "dnd-on": "cmd notification set_dnd on",
    "dnd-off": "cmd notification set_dnd off",
    "call-silence": "input keyevent KEYCODE_VOLUME_DOWN",
    "call-reject": "input keyevent KEYCODE_ENDCALL",
    "ring": (
        "input keyevent KEYCODE_WAKEUP; "
        "(cmd vibrator_manager synced oneshot 600 2>/dev/null || "
        "cmd vibrator vibrate 600 2>/dev/null || true); "
        "am start -a android.intent.action.SET_TIMER "
        "--ei android.intent.extra.alarm.LENGTH 1 "
        "--ez android.intent.extra.alarm.SKIP_UI true "
        "--es android.intent.extra.alarm.MESSAGE Atolye >/dev/null 2>&1 || true"
    ),
}


def _run_exec(serial, command, timeout=TIMEOUT):
    data = bytearray()
    with open_service(serial, "exec:" + command, timeout=timeout) as sock:
        while part := sock.recv(1 << 14):
            data += part
    return data.decode(errors="replace")


def open_url(service, url):
    url = url.strip()
    if not re.match(r"^https?://", url, re.I) or re.search(r"[\s\x00-\x1f\x7f]", url):
        raise PhoneError("Geçerli bir http:// veya https:// bağlantısı girin.")
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise PhoneError("Geçerli bir http:// veya https:// bağlantısı girin.")
    _run_exec(connect(service),
              f"am start -a android.intent.action.VIEW -d {shlex.quote(url)} >/dev/null 2>&1")
    return url


def dial(service, number):
    cleaned = re.sub(r"[\s().\-]+", "", number.strip())
    if not re.fullmatch(r"[+*#0-9]{3,25}", cleaned) or sum(ch.isdigit() for ch in cleaned) < 3:
        raise PhoneError("Geçerli bir telefon numarası girin.")
    _run_exec(connect(service),
              f"am start -a android.intent.action.DIAL -d {shlex.quote('tel:' + cleaned)} >/dev/null 2>&1")
    return cleaned


# "input text" yalnızca sanal klavyedeki karakterleri yazabilir; ş, ğ, ı gibi harfte
# metnin tamamını bırakıp hata verir.
_PLAIN = str.maketrans({"ı": "i", "ß": "ss", "“": '"', "”": '"', "„": '"', "‘": "'", "’": "'",
                        "–": "-", "—": "-", "…": "..."})


def _plain_text(text):
    decomposed = unicodedata.normalize("NFKD", text.translate(_PLAIN))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _input_text(serial, text):
    """Metni seçili alana yazar; komut başarılıysa hiçbir şey yazdırmaz."""
    encoded = text.replace(" ", "%s")
    return not _run_exec(serial, f"input text {shlex.quote(encoded)} 2>&1").strip()


def type_text(service, text):
    """Metni cihaza ulaştırır: "typed" yazıldı, "plain" harfleri sadeleştirilip yazıldı,
    "shared" yazılamadığı için telefonun paylaşma ekranında açıldı."""
    normalized = re.sub(r"\r\n|\r|\n", " ", text).strip()
    if not normalized:
        raise PhoneError("Gönderilecek metin boş.")
    if len(normalized) > 500:
        normalized = normalized[:500]
    serial = connect(service)
    state = _run_exec(serial, "getprop ro.build.characteristics; "
                              "dumpsys input_method | grep mServedInputConnection=")
    is_tv = "tv" in state.partition("\n")[0].strip().split(",")
    focused = "mServedInputConnection=null" not in state
    if focused and _input_text(serial, normalized):
        return "typed"
    if is_tv:   # TV'de metin alacak bir paylaşma ekranı yok
        if not focused:
            raise PhoneError("TV'de seçili bir yazı alanı yok. Önce arama kutusu gibi bir alan seçin.")
        plain = _plain_text(normalized)
        if plain != normalized and plain.isascii() and _input_text(serial, plain):
            return "plain"
        raise PhoneError("TV bu metindeki karakterleri yazamıyor.")
    output = _run_exec(serial, "am start -a android.intent.action.SEND -t text/plain "
                               f"--es android.intent.extra.TEXT {shlex.quote(normalized)} 2>&1")
    if re.search(r"^Error|Exception", output, re.M):
        raise PhoneError("Metin telefonda açılamadı.")
    return "shared"


def control(service, action):
    command = CONTROL_COMMANDS.get(action)
    if not command:
        raise PhoneError(f"Bilinmeyen kontrol eylemi: {action}")
    _run_exec(connect(service), command)
    return action


def list_apps(service):
    output = _run_exec(connect(service), "pm list packages -3 2>/dev/null")
    apps = []
    seen_pkgs = set()
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("package:"):
            continue
        pkg = line[len("package:"):].strip()
        if not re.fullmatch(r"[A-Za-z0-9._]+", pkg) or pkg in seen_pkgs:
            continue
        seen_pkgs.add(pkg)
        apps.append({"package": pkg, "name": app_name(pkg)})
    apps.sort(key=lambda item: (item["name"].lower(), item["package"]))
    return apps


def print_apps(service):
    try:
        print(json.dumps(list_apps(service), ensure_ascii=False))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def _mime_for_image(name):
    suffix = Path(name).suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".heic": "image/heic",
    }.get(suffix, "application/octet-stream")


def latest_photo(service):
    """Telefondaki en yeni fotoğrafı indirir ve pano için PNG kopyasını hazırlar."""
    serial = connect(service)
    find_cmd = (
        "sh -c 'for d in /sdcard/DCIM/Camera /sdcard/DCIM /sdcard/Pictures; do "
        "[ -d \"$d\" ] || continue; "
        "f=$(ls -1t \"$d\" 2>/dev/null | grep -iE \"\\.(jpe?g|png|webp|heic)$\" | head -n 1); "
        "if [ -n \"$f\" ]; then printf \"%s/%s\\n\" \"$d\" \"$f\"; exit 0; fi; done'"
    )
    remote_path = _run_exec(serial, find_cmd).strip().splitlines()
    remote_path = remote_path[0].strip() if remote_path else ""
    if not remote_path or not remote_path.startswith("/sdcard/"):
        raise PhoneError("Telefonda fotoğraf bulunamadı.")
    name = os.path.basename(remote_path)
    cache_dir = mount_point(service).parent / "latest"
    cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    orig_path = cache_dir / name
    phone = Phone(serial)
    stream = phone.stream(remote_path, 0)
    try:
        with orig_path.open("wb") as handle:
            while part := stream.recv(1 << 16):
                handle.write(part)
    finally:
        stream.close()
    if not orig_path.exists() or orig_path.stat().st_size == 0:
        orig_path.unlink(missing_ok=True)
        raise PhoneError("Son fotoğraf okunamadı.")
    orig_mime = _mime_for_image(name)
    clipboard_path = orig_path
    clipboard_mime = orig_mime
    if orig_mime != "image/png":
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(orig_path)).apply_embedded_orientation()
            png_path = cache_dir / "clipboard.png"
            pixbuf.savev(str(png_path), "png", [], [])
            clipboard_path = png_path
            clipboard_mime = "image/png"
        except Exception:
            pass
    return {
        "path": str(orig_path),
        "clipboard_path": str(clipboard_path),
        "name": name,
        "mime": clipboard_mime,
        "orig_mime": orig_mime,
    }


def print_latest_photo(service):
    try:
        print(json.dumps(latest_photo(service), ensure_ascii=False))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


# Ekran görüntüsü

PNG_START = b"\x89PNG\r\n\x1a\n"
PNG_END = b"IEND\xaeB`\x82"


def _screenshot_failure_reason(serial, empty_output):
    data = bytearray()
    try:
        with open_service(serial, "exec:dumpsys power | grep -E 'mWakefulness=|Display Power:'") as sock:
            while part := sock.recv(4096):
                data += part
    except OSError:
        pass
    text = data.decode(errors="replace")
    if any(token in text for token in ("mWakefulness=Asleep", "mWakefulness=Dozing", "state=OFF")):
        return "Telefonun ekranı kapalı. Ekranı açıp yeniden deneyin."
    if empty_output:
        return "Ekran görüntüsü alınamadı. Korumalı bir uygulama (banka, gizli sekme vb.) açık olabilir."
    return "Telefon ekran görüntüsünü vermedi."


def screenshot(service):
    """Ekranın PNG görüntüsü; telefona dosya yazılmaz."""
    serial = connect(service)
    data = bytearray()
    with open_service(serial, "exec:screencap -p 2>/dev/null") as sock:
        if hasattr(sock, "settimeout"):
            sock.settimeout(TRANSFER_TIMEOUT)
        while part := sock.recv(1 << 16):
            data += part
    # Birden çok ekranı olan telefonlar görüntüden önce veya sonra uyarı yazabilir.
    start = data.find(PNG_START)
    end = data.find(PNG_END, start) if start >= 0 else -1
    if start < 0 or end < 0:
        raise PhoneError(_screenshot_failure_reason(serial, len(data) == 0))
    return bytes(data[start:end + len(PNG_END)])


def print_screenshot(service):
    try:
        data = screenshot(service)
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    return 0


# Dosya gönderme

def resolve_send_dir(subdir):
    if subdir not in SEND_DIRS:
        raise PhoneError(f"Geçersiz hedef klasör: {subdir}")
    return f"{STORAGE}/{subdir}"


def send_files(service, paths, remote_dir=SEND_DIR, on_progress=None):
    phone = Phone(connect(service))
    total = len(paths)
    results = []
    for index, path in enumerate(paths, 1):
        name = Path(path).name
        last_sent = -PROGRESS_STEP

        def report(sent, size, _index=index, _name=name):
            nonlocal last_sent
            if on_progress and (sent - last_sent >= PROGRESS_STEP or sent == size):
                last_sent = sent
                on_progress(_index, total, _name, sent, size)

        results.append(phone.send(path, remote_dir, on_progress=report if on_progress else None))
    return results


def _find_wireless_service():
    """Otomatik dosya gönderimi için ağdaki ilk kablosuz telefonu bulur."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    base = Path(runtime) / "atolye"
    if base.is_dir():
        for entry in sorted(base.iterdir()):
            if (entry / "address").is_file():
                return entry.name
    try:
        output = host_query("host:devices")
    except OSError:
        output = ""
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serial = parts[0]
            if ":" in serial or serial.startswith("adb-"):
                return serial
    raise PhoneError("Ağda bağlı kablosuz telefon bulunamadı.")


def pick_files():
    """GTK4 dosya seçiciyle gönderilecek yerel dosyaları seçtirir."""
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    Gtk.init()
    dialog = Gtk.FileDialog(title="Telefona Gönderilecek Dosyaları Seçin")
    loop = GLib.MainLoop()
    selected = []

    def finish(source, result):
        try:
            files = source.open_multiple_finish(result)
            for index in range(files.get_n_items()):
                path = files.get_item(index).get_path()
                if path:
                    selected.append(path)
        except GLib.Error:
            pass
        finally:
            loop.quit()

    dialog.open_multiple(None, None, finish)
    loop.run()
    return selected


def _parse_send_flags(args):
    progress = False
    subdir = None
    rest = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--progress":
            progress = True
            index += 1
        elif token == "--dir" and index + 1 < len(args):
            subdir = args[index + 1]
            index += 2
        else:
            rest.append(token)
            index += 1
    return progress, subdir, rest


def print_sent(service, paths, *, subdir=None, progress=False):
    try:
        remote_dir = resolve_send_dir(subdir) if subdir is not None else None
        if not paths:
            paths = pick_files()
        if not paths:
            print(json.dumps({"type": "done", "files": []}) if progress else "[]", flush=True)
            return 0
        if progress:
            def on_progress(index, total, name, sent, size):
                print(json.dumps({
                    "type": "progress",
                    "file": name,
                    "index": index,
                    "total": total,
                    "sent": sent,
                    "size": size,
                }, ensure_ascii=False), flush=True)

            files = send_files(
                service, paths,
                remote_dir=remote_dir or SEND_DIR,
                on_progress=on_progress,
            )
            print(json.dumps({"type": "done", "files": files}, ensure_ascii=False), flush=True)
        elif remote_dir is not None:
            print(json.dumps(send_files(service, paths, remote_dir=remote_dir)))
        else:
            print(json.dumps(send_files(service, paths)))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


# Ekran kaydı

def record_screen(service, output_path):
    """SIGTERM/SIGINT gelene veya 180 sn dolana kadar ekranı kaydedip output_path'e indirir."""
    serial = connect(service)
    remote = f"/data/local/tmp/atolye-rec-{os.getpid()}.mp4"
    output = Path(output_path)
    stop = threading.Event()
    prev_term = signal.getsignal(signal.SIGTERM)
    prev_int = signal.getsignal(signal.SIGINT)

    def _on_stop(*_args):
        stop.set()

    signal.signal(signal.SIGTERM, _on_stop)
    signal.signal(signal.SIGINT, _on_stop)
    try:
        command = (f"exec:sh -c 'screenrecord --time-limit 180 {shlex.quote(remote)} "
                   f">/dev/null 2>&1 & p=$!; echo $p; wait $p'")
        remote_pid = None
        stop_sent_at = None
        with open_service(serial, command) as sock:
            sock.settimeout(0.5)
            buf = b""
            while remote_pid is None:
                try:
                    chunk = sock.recv(256)
                except TimeoutError:
                    if stop.is_set():
                        break
                    continue
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    line = buf.split(b"\n", 1)[0].decode(errors="replace").strip()
                    if line.isdigit():
                        remote_pid = line
                    else:
                        break
            while True:
                if stop.is_set() and stop_sent_at is None:
                    stop_sent_at = time.monotonic()
                    if remote_pid:
                        try:
                            with open_service(serial, f"exec:kill -INT {remote_pid}") as killer:
                                while killer.recv(256):
                                    pass
                        except OSError:
                            pass
                if stop_sent_at is not None and time.monotonic() - stop_sent_at > 5:
                    break
                try:
                    part = sock.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not part:
                    break
        output.parent.mkdir(parents=True, exist_ok=True)
        phone = Phone(serial)
        stream = phone.stream(remote, 0)
        try:
            with output.open("wb") as handle:
                while part := stream.recv(1 << 16):
                    handle.write(part)
        finally:
            stream.close()
    finally:
        signal.signal(signal.SIGTERM, prev_term)
        signal.signal(signal.SIGINT, prev_int)
        try:
            with open_service(serial, f"exec:rm -f {shlex.quote(remote)}") as cleaner:
                while cleaner.recv(256):
                    pass
        except OSError:
            pass
    if not output.exists() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        raise PhoneError("Ekran kaydı oluşturulamadı. Ekran kapalı ya da korumalı bir uygulama açık olabilir.")
    return str(output)


def print_recorded(service, output_path):
    try:
        print(record_screen(service, output_path))
    except (PhoneError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


# Bağlama

def mount_point(service):
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(runtime) / "atolye" / service.replace("/", "_") / "Telefon"


def unmount(path):
    subprocess.run(["fusermount3", "-uzq", "--", str(path)], check=False,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def mount(path):
    """fusermount3 klasörü bağlar ve /dev/fuse tanıtıcısını soketten gönderir."""
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with ours, theirs:
        try:
            result = subprocess.run(
                ["fusermount3", "-o", "ro,nosuid,nodev,noexec,fsname=atolye-telefon,subtype=atolye",
                 "--", str(path)],
                env={**os.environ, "_FUSE_COMMFD": str(theirs.fileno())},
                pass_fds=[theirs.fileno()], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False)
        except FileNotFoundError as error:
            raise PhoneError("fuse3 paketi kurulu değil.") from error
        if result.returncode:
            raise PhoneError(result.stderr.decode(errors="replace").strip()
                             or "Klasör bağlanamadı.")
        fds = array.array("i")
        _, ancillary, *_ = ours.recvmsg(1, socket.CMSG_SPACE(fds.itemsize))
        for level, kind, data in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(data[:fds.itemsize])
    if not fds:
        unmount(path)
        raise PhoneError("Klasör bağlanamadı.")
    os.set_inheritable(fds[0], False)
    return fds[0]


def _watch(phone, service, path):
    """Telefon ağdan çıkınca klasörü kaldırır; bağlantı noktası değiştiyse yeniden bağlanır."""
    failures = 0
    while failures < MAX_FAILURES:
        time.sleep(CHECK_INTERVAL)
        if is_online(phone.serial):
            failures = 0
            continue
        try:
            phone.serial = connect(service)
            failures = 0
        except PhoneError:
            failures += 1
    unmount(path)


def _serve(service, path, ready):
    try:
        phone = Phone(connect(service))
        phone.stat(STORAGE)
        _save_label(service, phone.serial)
        unmount(path)   # çökmüş bir önceki bağlantıdan kalan
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = mount(path)
    except (PhoneError, OSError) as error:
        os.write(ready, str(error).encode())
        return 1
    signal.signal(signal.SIGTERM, lambda *_: unmount(path))
    threading.Thread(target=_watch, args=(phone, service, path), daemon=True).start()
    os.close(ready)
    try:
        FileSystem(fd, phone).serve()
    finally:
        unmount(path)
        os.close(fd)
    return 0


def main(args):
    """Klasörü bağlar, yolunu yazar ve çıkar; bağlantıyı arkadaki süreç sürdürür."""
    if len(args) == 2 and args[0] == "--notifications" and args[1]:
        return print_notifications(args[1])
    if len(args) == 2 and args[0] == "--status" and args[1]:
        return print_status(args[1])
    if len(args) >= 2 and args[0] == "--watch-notifications" and args[1]:
        interval = 10
        if len(args) == 4 and args[2] == "--interval":
            try:
                interval = int(args[3])
            except ValueError:
                print("Geçersiz yoklama aralığı.", file=sys.stderr)
                return 2
        elif len(args) != 2:
            print("Kullanım: atolye-phone --watch-notifications HİZMET_ADI [--interval SANİYE]",
                  file=sys.stderr)
            return 2
        return watch_notifications(args[1], interval=interval)
    if len(args) == 2 and args[0] == "--screenshot" and args[1]:
        return print_screenshot(args[1])
    if len(args) == 2 and args[0] == "--latest-photo" and args[1]:
        return print_latest_photo(args[1])
    if len(args) == 2 and args[0] == "--apps" and args[1]:
        return print_apps(args[1])
    if len(args) == 3 and args[0] == "--open-url" and args[1] and args[2]:
        try:
            open_url(args[1], args[2])
            return 0
        except (PhoneError, OSError) as error:
            print(error, file=sys.stderr)
            return 1
    if len(args) == 3 and args[0] == "--dial" and args[1] and args[2]:
        try:
            dial(args[1], args[2])
            return 0
        except (PhoneError, OSError) as error:
            print(error, file=sys.stderr)
            return 1
    if len(args) == 3 and args[0] == "--type-text" and args[1] and args[2]:
        try:
            print(type_text(args[1], args[2]))
            return 0
        except (PhoneError, OSError) as error:
            print(error, file=sys.stderr)
            return 1
    if len(args) == 3 and args[0] == "--control" and args[1] and args[2]:
        try:
            control(args[1], args[2])
            return 0
        except (PhoneError, OSError) as error:
            print(error, file=sys.stderr)
            return 1
    if len(args) >= 2 and args[0] == "--connect":
        return print_connected(args[1], args[2:])
    if len(args) == 3 and args[0] == "--pair" and args[1] and args[2]:
        return print_paired(args[1], args[2])
    if len(args) == 2 and args[0] == "--label" and args[1]:
        return print_label(args[1])
    if len(args) == 2 and args[0] == "--address" and args[1]:
        return print_address(args[1])
    if len(args) == 2 and args[0] == "--disconnect" and args[1]:
        return print_disconnect(args[1])
    if len(args) >= 2 and args[0] == "--send":
        progress, subdir, rest = _parse_send_flags(args[1:])
        if not rest or not rest[0]:
            print("Kullanım: atolye-phone --send [--progress] [--dir KLASÖR] HİZMET_ADI [DOSYA...]",
                  file=sys.stderr)
            return 2
        return print_sent(rest[0], rest[1:], subdir=subdir, progress=progress)
    if len(args) >= 2 and args[0] == "--send-auto":
        progress, subdir, paths = _parse_send_flags(args[1:])
        if not paths:
            print("Kullanım: atolye-phone --send-auto [--progress] [--dir KLASÖR] DOSYA...",
                  file=sys.stderr)
            return 2
        try:
            service = _find_wireless_service()
        except PhoneError as error:
            print(error, file=sys.stderr)
            return 1
        return print_sent(service, paths, subdir=subdir, progress=progress)
    if len(args) == 3 and args[0] == "--record" and args[1] and args[2]:
        return print_recorded(args[1], args[2])
    if len(args) != 1 or not args[0] or args[0].startswith("--"):
        print("Kullanım: atolye-phone [--notifications | --status | --screenshot | --latest-photo |\n"
              "                        --apps | --label | --address | --disconnect] HİZMET_ADI\n"
              "          atolye-phone --watch-notifications HİZMET_ADI [--interval SANİYE]\n"
              "          atolye-phone [--open-url | --dial | --type-text | --control] HİZMET_ADI DEĞER\n"
              "          atolye-phone --connect IP:BAĞLANTI_NOKTASI [BİLİNEN_AD...]\n"
              "          atolye-phone --pair HEDEF KOD\n"
              "          atolye-phone --send [--progress] [--dir KLASÖR] HİZMET_ADI [DOSYA...]\n"
              "          atolye-phone --send-auto [--progress] [--dir KLASÖR] DOSYA...\n"
              "          atolye-phone --record HİZMET_ADI ÇIKTI_DOSYASI", file=sys.stderr)
        return 2
    service = args[0]
    path = mount_point(service)
    try:
        if os.path.ismount(path):
            print(path)
            return 0
    except OSError:
        pass

    reader, writer = os.pipe()
    if os.fork() == 0:
        status = 1
        try:
            os.close(reader)
            os.setsid()
            null = os.open(os.devnull, os.O_RDWR)
            for target in (0, 1, 2):
                os.dup2(null, target)
            status = _serve(service, path, writer)
        finally:
            os._exit(status)
    os.close(writer)
    with os.fdopen(reader, "rb") as stream:
        error = stream.read().decode(errors="replace")
    if error or not os.path.ismount(path):
        print(error or "Telefon bağlanamadı.", file=sys.stderr)
        return 1
    print(path)
    return 0
