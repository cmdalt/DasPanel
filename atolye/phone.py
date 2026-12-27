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
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ADB_PORT = 5037
SERVICE_TYPE = "_adb-tls-connect._tcp"
PAIRING_SERVICE_TYPE = "_adb-tls-pairing._tcp"
STORAGE = "/sdcard"
SEND_DIR = "/sdcard/Download"
BLOCK = 1 << 17       # 128 KiB; küçük resim ve ilk okumalar daha hızlı açılır
CACHED_BLOCKS = 32    # açık dosya başına bellekte tutulan parça (4 MiB)
SKIPPABLE = 8         # bu kadar parça ilerisi için yeni akış açılmaz (1 MiB)
TTL = 10              # saniye; ad ve boyutların önbellekte kalma süresi
STATFS_TTL = 30       # saniye; depolama alanı bilgisinin önbellekte kalma süresi
TIMEOUT = 15
CHECK_INTERVAL = 15
MAX_FAILURES = 3

SYNC_HEAD = struct.Struct("<4sI")
SYNC_DATA_MAX = 65536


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


def _server():
    return socket.create_connection(("127.0.0.1", ADB_PORT), timeout=TIMEOUT)


def host_query(text):
    with _server() as sock:
        _request(sock, text)
        return _read_exact(sock, int(_read_exact(sock, 4), 16)).decode(errors="replace")


def open_service(serial, service):
    sock = _server()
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
            try:
                sock.sendall(b"RECV" + struct.pack("<I", len(data)) + data)
            except BaseException:
                sock.close()
                raise
            return _SyncRecvStream(sock)
        # Hata metni içeriğe karışmasın diye stderr atılır.
        command = f"dd if={shlex.quote(path)} bs={BLOCK} skip={block} 2>/dev/null"
        return open_service(self.serial, "exec:" + command)

    def statfs(self, path=STORAGE):
        """Depolama alanını 4096 baytlık bloklar olarak verir: (toplam, boş, kullanılabilir)."""
        data = bytearray()
        with open_service(self.serial, f"exec:df -k {shlex.quote(path)} 2>/dev/null") as sock:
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

    def send(self, local_path, remote_dir=SEND_DIR):
        """Yerel dosyayı telefona sync: SEND ile kopyalar ve Medya Deposu'nu bilgilendirir."""
        local = Path(local_path)
        if not local.is_file():
            raise PhoneError(f"Dosya bulunamadı: {local.name}")
        remote_path = self._unique_remote_path(remote_dir, local)
        spec = f"{remote_path},{stat.S_IFREG | 0o644}".encode(errors="surrogateescape")
        with open_service(self.serial, "sync:") as sock:
            sock.sendall(b"SEND" + struct.pack("<I", len(spec)) + spec)
            with local.open("rb") as handle:
                while chunk := handle.read(SYNC_DATA_MAX):
                    sock.sendall(b"DATA" + struct.pack("<I", len(chunk)) + chunk)
            mtime = int(local.stat().st_mtime) & 0xFFFFFFFF
            sock.sendall(b"DONE" + struct.pack("<I", mtime))
            tag, length = SYNC_HEAD.unpack(_read_exact(sock, SYNC_HEAD.size))
            if tag == b"FAIL":
                message = _read_exact(sock, length).decode(errors="replace")
                raise PhoneError(message or "Dosya gönderilemedi.")
            if tag != b"OKAY":
                raise PhoneError("Dosya gönderilemedi.")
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
        self._infos = {}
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
                if opcode in (FORGET, BATCH_FORGET, INTERRUPT):
                    continue
                if opcode == INIT:
                    self._reply(unique, self._init(body))
                elif opcode == DESTROY:
                    self._reply(unique)
                else:
                    pool.submit(self._handle, opcode, unique, node, body)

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

    def _node(self, path):
        with self._lock:
            if path not in self._ids:
                self._ids[path] = len(self._ids) + 1
                self._paths[self._ids[path]] = path
            return self._ids[path]

    def _info(self, path):
        cached = self._infos.get(path)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        info = self._phone.stat(self._root + path)
        self._infos[path] = (time.monotonic() + TTL, info)
        return info

    def _attr(self, node, info):
        mode = stat.S_IFDIR | 0o500 if info.is_dir else stat.S_IFREG | 0o400
        times = [info.mtime] * 3
        return ATTR.pack(node, info.size, (info.size + 511) // 512, *times, 0, 0, 0,
                         mode, 2 if info.is_dir else 1, self._uid, self._gid, 0, 4096, 0)

    def _lookup(self, node, body):
        name = os.fsdecode(body.split(b"\0", 1)[0])
        path = f"{self._paths[node]}/{name}"
        info = self._info(path)
        node = self._node(path)
        return struct.pack("<4QII", node, 0, TTL, TTL, 0, 0) + self._attr(node, info)

    def _getattr(self, node, _body):
        return struct.pack("<QII", TTL, 0, 0) + self._attr(node, self._info(self._paths[node]))

    def _add_handle(self, value):
        with self._lock:
            self._last_handle += 1
            self._handles[self._last_handle] = value
            return struct.pack("<QII", self._last_handle, 0, 0)

    def _open(self, node, body):
        if struct.unpack_from("<I", body)[0] & os.O_ACCMODE != os.O_RDONLY:
            raise OSError(errno.EROFS, "salt okunur")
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
        path = self._paths[node]
        entries = self._phone.listdir(self._root + path)
        expires = time.monotonic() + TTL
        listing = [(node, ".", True), (node, "..", True)]
        for name, info in entries.items():
            child = f"{path}/{name}"
            self._infos[child] = (expires, info)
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
    "com.facebook.katana": "Facebook",
    "com.facebook.orca": "Messenger",
    "com.android.vending": "Google Play",
    "org.telegram.messenger": "Telegram",
    "org.thoughtcrime.securesms": "Signal",
}
GENERIC_PARTS = {"android", "app", "apps", "mobile", "client", "messenger", "main"}


def app_name(package):
    """Uygulamanın görünen adı adb'den okunamaz; bilinmiyorsa paket adından türetilir."""
    if package in APP_NAMES:
        return APP_NAMES[package]
    parts = package.split(".")
    useful = [part for part in parts[1:] if part.lower() not in GENERIC_PARTS] or parts
    return useful[-1].replace("_", " ").capitalize()


def parse_notifications(dump):
    records, current, listing = [], None, False
    for line in dump.splitlines():
        if not listing:
            listing = line == LIST_START
        elif LIST_END.match(line):
            break
        elif match := RECORD.match(line):
            current = (match[1], match[2] or match[1], [])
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
        # Müzik çalar, indirme çubuğu ve "hata ayıklama açık" gibi kalıcı olanlar atlanır.
        if "ONGOING_EVENT" in flags:
            continue
        found.append({
            "key": key,
            "app": app_name(package),
            "title": extras.get("android.title", "").strip(),
            "text": (extras.get("android.text") or extras.get("android.bigText", "")).strip(),
            "time": next(filter(None, times), 0),
            "group": fields.get("groupKey"),
            "once": "ONLY_ALERT_ONCE" in flags,
            "summary": "GROUP_SUMMARY" in flags,
        })

    # Grubun özeti, içindeki bildirimler zaten görünüyorsa yinelenmez.
    groups = {item["group"] for item in found if not item["summary"]}
    shown = [{key: item[key] for key in ("key", "app", "title", "text", "time", "once")} for item in found
             if (item["title"] or item["text"])
             and not (item["summary"] and item["group"] in groups)]
    return sorted(shown, key=lambda item: -item["time"])


def notifications(service):
    data = bytearray()
    with open_service(connect(service), "exec:dumpsys notification --noredact") as sock:
        while part := sock.recv(1 << 16):
            data += part
    dump = data.decode(errors="replace")
    if LIST_START not in dump and not all(part in dump for part in DUMP_PARTS):
        raise PhoneError("Telefon bildirimleri vermedi.")
    return parse_notifications(dump)


def print_notifications(service):
    try:
        print(json.dumps(notifications(service)))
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

def send_files(service, paths, remote_dir=SEND_DIR):
    phone = Phone(connect(service))
    return [phone.send(path, remote_dir) for path in paths]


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


def print_sent(service, paths):
    try:
        if not paths:
            paths = pick_files()
        if not paths:
            print("[]")
            return 0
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
    if len(args) == 2 and args[0] == "--screenshot" and args[1]:
        return print_screenshot(args[1])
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
    if len(args) >= 2 and args[0] == "--send" and args[1]:
        return print_sent(args[1], args[2:])
    if len(args) == 3 and args[0] == "--record" and args[1] and args[2]:
        return print_recorded(args[1], args[2])
    if len(args) != 1 or not args[0] or args[0].startswith("--"):
        print("Kullanım: atolye-phone [--notifications | --screenshot | --label | "
              "--address | --disconnect] HİZMET_ADI\n"
              "          atolye-phone --connect IP:BAĞLANTI_NOKTASI [BİLİNEN_AD...]\n"
              "          atolye-phone --pair HEDEF KOD\n"
              "          atolye-phone --send HİZMET_ADI [DOSYA...]\n"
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
