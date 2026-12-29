"""Telefon klasörü testleri. Gerçek telefona, adb'ye ve FUSE'a dokunmaz."""

import errno
import json
import os
import signal
import shutil
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from atolye import phone

ROOT = Path(__file__).resolve().parents[1]


class FakePhone:
    def __init__(self, files):
        self.files = files
        self.streams = []

    def stat(self, path):
        if path == phone.STORAGE:
            return phone.Info(stat.S_IFDIR, 0, 1)
        if path not in self.files:
            raise OSError(errno.ENOENT, "yok")
        return phone.Info(stat.S_IFREG, len(self.files[path]), 1)

    def listdir(self, path):
        return {name[len(path) + 1:]: self.stat(name) for name in self.files}

    def stream(self, path, block):
        self.streams.append(block)
        return FakeStream(self.files[path][block * phone.BLOCK:])


class FakeStream:
    def __init__(self, data):
        self.data = data

    def recv(self, size):
        part, self.data = self.data[:min(size, 70000)], self.data[min(size, 70000):]
        return part

    def close(self):
        self.data = b""


class RemoteFileTest(unittest.TestCase):
    def setUp(self):
        self.data = os.urandom(1000) * 13000   # yaklaşık 12,4 parça
        self.phone = FakePhone({"/sdcard/a": self.data})
        self.file = phone.RemoteFile(self.phone, "/sdcard/a", len(self.data))

    def test_sequential_reads_use_one_stream(self):
        step = 1 << 17
        read = b"".join(self.file.read(i, step) for i in range(0, len(self.data), step))
        self.assertEqual(read, self.data)
        self.assertEqual(self.phone.streams, [0])

    def test_seeks_and_bounds(self):
        for offset in (len(self.data) - 10, 5, phone.BLOCK - 3, 7 * phone.BLOCK + 1):
            self.assertEqual(self.file.read(offset, 4096), self.data[offset:offset + 4096])
        self.assertEqual(self.file.read(len(self.data) + 5, 10), b"")
        self.assertLessEqual(len(self.file._blocks), phone.CACHED_BLOCKS)

    def test_truncated_stream_is_an_error(self):
        self.phone.files["/sdcard/a"] = b"kisa"
        with self.assertRaises(OSError) as caught:
            self.file.read(0, 100)
        self.assertEqual(caught.exception.errno, errno.EIO)


class FileSystemTest(unittest.TestCase):
    def setUp(self):
        self.fs = phone.FileSystem(-1, FakePhone({
            f"/sdcard/{i:03} ışık.jpg": b"x" * i for i in range(200)}))

    def test_readdir_pages_through_everything(self):
        handle = struct.unpack_from("<Q", self.fs._opendir(1, b""))[0]
        names, offset = [], 0
        while data := self.fs._readdir(1, phone.READ_IN.pack(handle, offset, 1000)):
            self.assertLessEqual(len(data), 1000)
            while data:
                _node, offset, length, _kind = phone.DIRENT.unpack_from(data)
                names.append(data[24:24 + length].decode())
                data = data[(24 + length + 7) // 8 * 8:]
        self.assertEqual(len(names), 202)
        self.assertEqual(names[2], "000 ışık.jpg")

    def test_lookup_and_read_only(self):
        entry = self.fs._lookup(1, "005 ışık.jpg".encode() + b"\0")
        self.assertEqual(len(entry), 128)
        node = struct.unpack_from("<Q", entry)[0]
        with self.assertRaises(OSError) as caught:
            self.fs._open(node, struct.pack("<II", os.O_RDWR, 0))
        self.assertEqual(caught.exception.errno, errno.EROFS)
        handle = struct.unpack_from("<Q", self.fs._open(node, struct.pack("<II", 0, 0)))[0]
        self.assertEqual(self.fs._read(node, phone.READ_IN.pack(handle, 0, 99)), b"xxxxx")
        self.fs._release(node, struct.pack("<Q", handle))
        self.assertFalse(self.fs._handles)

    def test_reply_sizes_match_the_kernel(self):
        self.assertEqual(len(self.fs._init(struct.pack("<4I", 7, 41, 131072, 0))), 64)
        self.assertEqual(len(self.fs._getattr(1, b"")), 104)
        self.assertEqual(len(self.fs._statfs(1, b"")), 80)

    def test_statfs_caches_values_and_handles_errors(self):
        fake = FakePhone({})
        fake.statfs = mock.Mock(return_value=(1000, 400, 400))
        fs = phone.FileSystem(-1, fake)
        first = fs._statfs(1, b"")
        second = fs._statfs(1, b"")
        self.assertEqual(first, second)
        self.assertEqual(struct.unpack_from("<3Q", first), (1000, 400, 400))
        fake.statfs.assert_called_once_with(phone.STORAGE)

        broken = FakePhone({})
        broken.statfs = mock.Mock(side_effect=OSError(errno.EIO, "yok"))
        self.assertEqual(struct.unpack_from("<3Q", phone.FileSystem(-1, broken)._statfs(1, b"")),
                         (0, 0, 0))


def record(package, extras, flags="0", group="g", when=0, created=5):
    lines = [f"    NotificationRecord(0x0f: pkg={package} user=UserHandle{{0}} id=0 tag=null"
             f" importance=3 key=0|{package}|0|a: b|1: Notification(channel=x))",
             f"      flags={flags}", f"      groupKey={group}", "      notification=",
             f"            when={when}/{when}", "            extras={"]
    lines += [f"                {name}={value}" for name, value in extras.items()]
    return "\n".join([*lines, "            }", f"      mCreationTimeMs={created}(1970-01-01)"])


class NotificationTest(unittest.TestCase):
    def parse(self, *records, after=""):
        return phone.parse_notifications("\n".join(
            ["Current Notification Manager state:", "  Notification List:", *records,
             "  mArchive=Archive (1 notifications)", after]))

    def test_fields_and_order(self):
        old = record("com.google.android.gm", {
            "android.title": "String (Ali (iş))", "android.subText": "String (x)",
            "android.text": "SpannableString (bir\n  iki=2\n\nüç)", "android.infoText": "null",
        }, when=10)
        new = record("com.ornek.app", {"android.title": "String (Yeni)"}, group="h", created=20)
        self.assertEqual(self.parse(old, new), [
            {"key": "0|com.ornek.app|0|a: b|1", "app": "Ornek", "title": "Yeni", "text": "",
             "time": 20, "once": False},
            {"key": "0|com.google.android.gm|0|a: b|1", "app": "Gmail", "title": "Ali (iş)",
             "text": "bir\n  iki=2\n\nüç", "time": 10, "once": False}])

    def test_skips_summaries_empty_and_archived(self):
        title = {"android.title": "String (a)"}
        summary = "LOCAL_ONLY|GROUP_SUMMARY"
        found = self.parse(record("a.b", title), record("a.b", title, flags=summary),
                           record("a.c", title, flags=summary, group="tek"),
                           record("a.d", {}), after=record("a.e", title))
        self.assertEqual([item["app"] for item in found], ["B", "C"])

    def test_skips_ongoing_and_reports_alert_once(self):
        title = {"android.title": "String (a)"}
        found = self.parse(record("a.b", title, flags="ONGOING_EVENT|NO_CLEAR"),
                           record("a.c", title, flags="AUTO_CANCEL|ONLY_ALERT_ONCE"))
        self.assertEqual([(item["app"], item["once"]) for item in found], [("C", True)])

    def test_empty_list(self):
        self.assertEqual(self.parse(), [])

    def read(self, dump):
        with mock.patch.object(phone, "connect", return_value="s"), \
                mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(dump.encode())
            return phone.notifications("adb-RZ1-a")

    def test_no_notifications_is_not_an_error(self):
        # Telefon bu durumda "Notification List:" başlığını hiç yazmaz.
        self.assertEqual(self.read(
            "Current Notification Manager state:\n  mMaxPackageEnqueueRate=5.0\n"
            "  mArchive=Archive (100 notifications)\n  Snoozed notifications:\n"), [])

    def test_invalid_reply_is_an_error(self):
        for dump in ("", "Can't find service: notification\n",
                     "Current Notification Manager state:\n  Timeout"):
            with self.subTest(dump), self.assertRaises(phone.PhoneError):
                self.read(dump)


class ScreenshotTest(unittest.TestCase):
    PNG = phone.PNG_START + b"x" * 100000 + phone.PNG_END

    def capture(self, data):
        with mock.patch.object(phone, "connect", return_value="s"), \
                mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(data)
            return phone.screenshot("adb-RZ1-a")

    def test_image_is_returned_without_warnings(self):
        self.assertEqual(self.capture(self.PNG), self.PNG)
        self.assertEqual(self.capture(b"[Warning] Multiple displays\n" + self.PNG), self.PNG)
        self.assertEqual(self.capture(self.PNG + b"\ntrailing warning\n"), self.PNG)

    def test_missing_or_truncated_image_is_an_error(self):
        with mock.patch.object(phone, "_screenshot_failure_reason",
                               return_value="Telefon ekran görüntüsünü vermedi."):
            for data in (b"", b"error", self.PNG[:-20]):
                with self.subTest(data[:9]), self.assertRaises(phone.PhoneError):
                    self.capture(data)

    def test_failure_reason_detects_screen_off_and_protected(self):
        with mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(b"mWakefulness=Asleep\n")
            self.assertIn("kapalı", phone._screenshot_failure_reason("s", True))
        with mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(b"mWakefulness=Awake\n")
            self.assertIn("Korumalı", phone._screenshot_failure_reason("s", True))
            self.assertIn("vermedi", phone._screenshot_failure_reason("s", False))

    def test_option(self):
        with mock.patch.object(phone, "screenshot", return_value=self.PNG) as screenshot, \
                mock.patch("sys.stdout") as stdout:
            self.assertEqual(phone.main(["--screenshot", "adb-RZ1-a"]), 0)
        screenshot.assert_called_once_with("adb-RZ1-a")
        stdout.buffer.write.assert_called_once_with(self.PNG)


class RecordTest(unittest.TestCase):
    def test_record_screen_stops_pulls_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "rec.mp4"
            commands = []

            class RecSocket:
                def __init__(self):
                    self.sent = False
                    self.closed = False

                def settimeout(self, _timeout):
                    pass

                def recv(self, _size):
                    if not self.sent:
                        self.sent = True
                        os.kill(os.getpid(), signal.SIGTERM)
                        return b"4242\n"
                    if self.closed:
                        return b""
                    raise TimeoutError()

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    pass

            rec_sock = RecSocket()

            def fake_open(_serial, service):
                commands.append(service)
                if service.startswith("exec:sh -c "):
                    return rec_sock
                if service == "exec:kill -INT 4242":
                    rec_sock.closed = True
                return mock.MagicMock(__enter__=lambda s: FakeStream(b""), __exit__=lambda *a: None)

            with mock.patch.object(phone, "connect", return_value="s"), \
                    mock.patch.object(phone, "open_service", side_effect=fake_open), \
                    mock.patch.object(phone.Phone, "stream", return_value=FakeStream(b"mp4data")):
                saved = phone.record_screen("adb-RZ1-a", target)

            self.assertEqual(saved, str(target))
            self.assertEqual(target.read_bytes(), b"mp4data")
            self.assertIn("exec:kill -INT 4242", commands)
            self.assertTrue(any(cmd.startswith("exec:rm -f /data/local/tmp/atolye-rec-")
                                for cmd in commands))

    def test_record_option(self):
        with mock.patch.object(phone, "record_screen", return_value="/tmp/out.mp4") as rec, \
                mock.patch("sys.stdout"):
            self.assertEqual(phone.main(["--record", "adb-RZ1-a", "/tmp/out.mp4"]), 0)
        rec.assert_called_once_with("adb-RZ1-a", "/tmp/out.mp4")


class ConnectTest(unittest.TestCase):
    def setUp(self):
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        patches = [mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime.name),
                   mock.patch.object(phone, "_start_server"),
                   mock.patch.object(phone, "is_online", return_value=False)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def connect(self, known, serial=b"RZ1\n"):
        with mock.patch.object(phone, "_connect_to"), \
                mock.patch.object(phone, "unmount") as unmount, \
                mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(serial)
            name = phone.connect_address("192.168.1.2:5", known)
        unmount.assert_called_once_with(phone.mount_point(name))
        return name

    def test_address(self):
        for text in ("192.168.1.2:37903", " adb connect 192.168.1.2:37903\n", "192.168.1.2 : 37903"):
            self.assertEqual(phone.parse_address(text), "192.168.1.2:37903")
        for text in ("", "192.168.1.2", "192.168.1.2:", "192.168.1.2:0", "192.168.1.2:65536",
                     "192.168.1:5", "1.2.3.4:5:6", "telefon:5", "--x", "1.2.3.4:5;ls"):
            with self.subTest(text), self.assertRaises(phone.PhoneError):
                phone.parse_address(text)

    def test_stale_connection_is_renewed(self):
        with mock.patch.object(phone, "is_online", side_effect=[False, True]), \
                mock.patch.object(phone, "host_query",
                                  side_effect=[ConnectionError("yok"), "connected"]) as query:
            self.assertEqual(phone._connect_to("192.168.1.2:5"), "192.168.1.2:5")
        self.assertEqual([call.args[0] for call in query.call_args_list],
                         ["host:disconnect:192.168.1.2:5", "host:connect:192.168.1.2:5"])

    def test_known_name_is_kept(self):
        self.assertEqual(self.connect(["adb-RZ12-a", "adb-RZ1-b"]), "adb-RZ1-b")
        self.assertEqual(self.connect([]), "adb-RZ1")
        with self.assertRaises(phone.PhoneError):
            self.connect([], b"../x")

    def test_saved_address_is_tried_before_the_network(self):
        name = self.connect([])
        with mock.patch.object(phone, "_connect_to", side_effect=lambda s: s), \
                mock.patch.object(phone, "resolve") as resolve:
            self.assertEqual(phone.connect(name), "192.168.1.2:5")
        resolve.assert_not_called()

    def test_saved_address_is_dropped_when_the_phone_moved(self):
        name = self.connect([])
        with mock.patch.object(phone, "resolve", return_value="192.168.1.2:9"), \
                mock.patch.object(phone, "_connect_to",
                                  side_effect=[phone.PhoneError("yok"), "192.168.1.2:9"]):
            self.assertEqual(phone.connect(name), "192.168.1.2:9")
        self.assertFalse(phone._address_file(name).exists())

    def test_pair_code_validation(self):
        for raw in ("123456", "123 456", "123-456"):
            self.assertEqual(phone.parse_pair_code(raw), "123456")
        for raw in ("", "12345", "1234567", "abcdef"):
            with self.subTest(raw), self.assertRaises(phone.PhoneError):
                phone.parse_pair_code(raw)

    def test_pair_direct_and_avahi(self):
        with mock.patch.object(phone, "host_query",
                               return_value="Successfully paired to 192.168.1.2:41235") as query:
            self.assertEqual(phone.pair("192.168.1.2:41235", "123 456"), "192.168.1.2:41235")
        query.assert_called_once_with("host:pair:123456:192.168.1.2:41235")

        with mock.patch.object(phone, "resolve", return_value="192.168.1.2:42000") as resolve, \
                mock.patch.object(phone, "host_query",
                                  return_value="Failed: Wrong password or connection was dropped."):
            with self.assertRaisesRegex(phone.PhoneError, "yanlış"):
                phone.pair("adb-RZ1-pair", "654321")
        resolve.assert_called_once_with("adb-RZ1-pair", phone.PAIRING_SERVICE_TYPE)

    def test_label_reads_and_caches(self):
        with mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(b"\nPixel 9\x00Pro\nSM-G991B\n")
            self.assertEqual(phone.read_device_label("s"), "Pixel 9Pro")

        with mock.patch.object(phone, "connect", return_value="s") as connect, \
                mock.patch.object(phone, "read_device_label", return_value="Pixel 9"):
            self.assertEqual(phone.label("adb-RZ1-a"), "Pixel 9")
            self.assertEqual(phone.label("adb-RZ1-a"), "Pixel 9")
        connect.assert_called_once_with("adb-RZ1-a")

    def test_disconnect_unmounts_and_clears_address(self):
        name = self.connect([])
        with mock.patch.object(phone, "unmount") as unmount, \
                mock.patch.object(phone, "host_query", return_value="disconnected") as query:
            phone.disconnect(name)
        unmount.assert_called_once_with(phone.mount_point(name))
        query.assert_called_once_with("host:disconnect:192.168.1.2:5")
        self.assertFalse(phone._address_file(name).exists())

    def test_cli_connect_options(self):
        with mock.patch.object(phone, "pair", return_value="192.168.1.2:5") as pair, \
                mock.patch("sys.stdout"):
            self.assertEqual(phone.main(["--pair", "192.168.1.2:5", "123456"]), 0)
        pair.assert_called_once_with("192.168.1.2:5", "123456")

        with mock.patch.object(phone, "label", return_value="Pixel") as label, \
                mock.patch("sys.stdout"):
            self.assertEqual(phone.main(["--label", "adb-RZ1-a"]), 0)
        label.assert_called_once_with("adb-RZ1-a")

        with mock.patch.object(phone, "connect", return_value="192.168.1.2:5") as connect, \
                mock.patch("sys.stdout"):
            self.assertEqual(phone.main(["--address", "adb-RZ1-a"]), 0)
        connect.assert_called_once_with("adb-RZ1-a")

        with mock.patch.object(phone, "disconnect") as disconnect:
            self.assertEqual(phone.main(["--disconnect", "adb-RZ1-a"]), 0)
        disconnect.assert_called_once_with("adb-RZ1-a")


class LazyStartServerTest(unittest.TestCase):
    def test_skips_subprocess_when_server_is_running(self):
        with mock.patch.object(socket, "create_connection") as conn, \
                mock.patch.object(phone.subprocess, "run") as run:
            conn.return_value.__enter__.return_value = mock.MagicMock()
            phone._start_server()
        run.assert_not_called()

    def test_starts_server_when_connection_refused(self):
        with mock.patch.object(socket, "create_connection", side_effect=ConnectionRefusedError), \
                mock.patch.object(phone.subprocess, "run") as run:
            phone._start_server()
        run.assert_called_once()


class FileTransferTest(unittest.TestCase):
    def test_sync_recv_stream_decodes_chunks_and_errors(self):
        payload = (
            phone.SYNC_HEAD.pack(b"DATA", 5) + b"hello" +
            phone.SYNC_HEAD.pack(b"DATA", 6) + b" world" +
            phone.SYNC_HEAD.pack(b"DONE", 0)
        )
        ours, theirs = socket.socketpair()
        with ours, theirs:
            def writer():
                for i in range(0, len(payload), 3):
                    theirs.sendall(payload[i:i + 3])
            thread = threading.Thread(target=writer)
            thread.start()
            stream = phone._SyncRecvStream(ours)
            chunks = []
            while part := stream.recv(4):
                chunks.append(part)
            thread.join()
        self.assertEqual(b"".join(chunks), b"hello world")

        ours, theirs = socket.socketpair()
        with ours, theirs:
            theirs.sendall(phone.SYNC_HEAD.pack(b"FAIL", 3) + b"err")
            with self.assertRaises(OSError) as caught:
                phone._SyncRecvStream(ours).recv(16)
        self.assertEqual(caught.exception.errno, errno.EIO)

    def test_stream_uses_sync_recv_for_block_zero(self):
        sent = []
        fake_sock = mock.MagicMock()
        fake_sock.sendall.side_effect = sent.append
        with mock.patch.object(phone, "open_service", return_value=fake_sock) as service:
            stream = phone.Phone("s").stream("/sdcard/a.jpg", 0)
        self.assertIsInstance(stream, phone._SyncRecvStream)
        service.assert_called_once_with("s", "sync:")
        self.assertTrue(sent[0].startswith(b"RECV"))

    def test_statfs_parses_df_output(self):
        output = b"Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/fuse 120000 40000 80000 34% /sdcard\n"
        with mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(output)
            self.assertEqual(phone.Phone("s").statfs("/sdcard"), (30000, 20000, 20000))

    def test_send_avoids_collisions_and_triggers_media_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder) / "foto.png"
            local.write_bytes(b"pngbytes")
            calls = []
            sent = bytearray()

            class SyncSock:
                def sendall(self, data):
                    sent.extend(data)

                def recv(self, size):
                    return phone.SYNC_HEAD.pack(b"OKAY", 0)[:size]

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    pass

            def fake_open(_serial, service):
                calls.append(service)
                if service == "sync:":
                    return SyncSock()
                return mock.MagicMock(__enter__=lambda s: FakeStream(b""), __exit__=lambda *a: None)

            remote = phone.Phone("s")
            stat_results = [
                phone.Info(stat.S_IFREG, 1, 1),   # /sdcard/Download/foto.png exists
                OSError(errno.ENOENT, "yok"),     # /sdcard/Download/foto (1).png free
            ]
            with mock.patch.object(remote, "stat", side_effect=stat_results), \
                    mock.patch.object(phone, "open_service", side_effect=fake_open):
                result = remote.send(local)

            self.assertEqual(result, "/sdcard/Download/foto (1).png")
            self.assertTrue(sent.startswith(b"SEND"))
            self.assertIn(b"/sdcard/Download/foto (1).png,33188", sent)
            self.assertIn(b"DATA" + struct.pack("<I", 8) + b"pngbytes", sent)
            self.assertIn(b"DONE", sent)
            self.assertTrue(any("scan_file" in cmd and "MEDIA_SCANNER_SCAN_FILE" in cmd for cmd in calls))

    def test_send_raises_on_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder) / "a.txt"
            local.write_bytes(b"data")

            class FailSock:
                def __init__(self):
                    self.reply = phone.SYNC_HEAD.pack(b"FAIL", 4) + b"disk"

                def sendall(self, _data):
                    pass

                def recv(self, size):
                    part, self.reply = self.reply[:size], self.reply[size:]
                    return part

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    pass

            remote = phone.Phone("s")
            with mock.patch.object(remote, "stat", side_effect=OSError(errno.ENOENT, "yok")), \
                    mock.patch.object(phone, "open_service", return_value=FailSock()):
                with self.assertRaisesRegex(phone.PhoneError, "disk"):
                    remote.send(local)

    def test_send_cli_options(self):
        with mock.patch.object(phone, "pick_files", return_value=[]), \
                mock.patch("sys.stdout") as stdout:
            self.assertEqual(phone.main(["--send", "adb-RZ1-a"]), 0)
        stdout.write.assert_any_call("[]")

        with mock.patch.object(phone, "send_files", return_value=["/sdcard/Download/a.txt"]) as send, \
                mock.patch("sys.stdout") as stdout:
            self.assertEqual(phone.main(["--send", "adb-RZ1-a", "/tmp/a.txt"]), 0)
        send.assert_called_once_with("adb-RZ1-a", ["/tmp/a.txt"])
        stdout.write.assert_any_call(json.dumps(["/sdcard/Download/a.txt"]))


class ProtocolTest(unittest.TestCase):
    def test_request(self):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            theirs.sendall(b"OKAYFAIL0003yok")
            phone._request(ours, "host:x")
            self.assertEqual(theirs.recv(99), b"0006host:x")
            with self.assertRaisesRegex(ConnectionError, "yok"):
                phone._request(ours, "host:y")

    def test_path_is_quoted_for_the_phone_shell(self):
        with mock.patch.object(phone, "open_service") as service:
            phone.Phone("s").stream("/sdcard/a'; rm -rf x", 3)
        self.assertIn("if='/sdcard/a'\"'\"'; rm -rf x'", service.call_args.args[1])

    def test_unknown_option_is_not_a_phone(self):
        with mock.patch("sys.stderr"), mock.patch.object(phone, "connect") as connect:
            self.assertEqual(phone.main(["--notifications"]), 2)
        connect.assert_not_called()

    def test_packaged(self):
        self.assertIn("libexec/atolye-phone usr/libexec",
                      (ROOT / "debian/atolye.install").read_text())
        self.assertTrue(os.access(ROOT / "libexec/atolye-phone", os.X_OK))
        self.assertIn("/usr/libexec/atolye-phone", (ROOT / "shell/mac/phone.js").read_text())


@unittest.skipUnless(shutil.which("gjs"), "gjs yok")
class DisconnectTest(unittest.TestCase):
    """Kabuk modüllerini sahte yardımcı programla çalıştırır; ağa ve telefona dokunmaz."""

    HELPER = """#!/bin/sh
echo "$@" >> "%s"
case "$1" in
    --watch-notifications) echo '{"type":"error"}'; exec /bin/sleep 20 ;;
    --label) echo TV ;;
    --address) echo 192.168.1.2:5555 ;;
esac
"""
    SCRIPT = """
import GLib from 'gi://GLib';
import {Phones} from './phone.js';
import {PhoneNotifications} from './phone-notifications.js';

const TV = 'adb-TV1-abc';
const settings = {
    get_string: () => '', set_string() {}, get_int: () => 10, get_boolean: () => false,
    get_strv: () => [TV], set_strv() {}, connectObject() {}, disconnectObject() {},
};
const loop = new GLib.MainLoop(null, false);
const wait = ms => new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
    resolve();
    return GLib.SOURCE_REMOVE;
}));
let notifications = null;
const phones = new Phones(settings, () => notifications?.syncPhones());
phones._names.add(TV);   // ağda görünüyor
notifications = new PhoneNotifications(phones, settings, null);
const watching = () => Boolean(notifications._watchers.get(TV)?.handle);
const steps = [];
const step = () => steps.push([watching(), phones.isPaused(TV), phones.activeNames.length]);
(async () => {
    try {
        await wait(300);
        step();
        await phones.disconnect(TV);
        step();
        phones._names.delete(TV);   // ağdan çıkıp geri gelmek yeniden bağlamaz
        phones._changed();
        phones._names.add(TV);
        phones._fetchLabel(TV);
        notifications.setEnabled(TV, true);
        phones._changed();
        await wait(300);
        step();
        await phones.reconnect(TV);
        await wait(300);
        step();
        notifications.destroy();
        print(JSON.stringify(steps));
    } catch (e) {
        printerr(e.message, e.stack);
    }
    loop.quit();
})();
loop.run();
"""

    def test_disconnected_phone_stays_disconnected(self):
        gjs = shutil.which("gjs")
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            log = folder / "log"
            helper = folder / "helper"
            helper.write_text(self.HELPER % log)
            helper.chmod(0o755)
            source = (ROOT / "shell/mac/phone.js").read_text()
            (folder / "phone.js").write_text(source.replace("/usr/libexec/atolye-phone", str(helper)))
            source = (ROOT / "shell/mac/phone-notifications.js").read_text()
            for line in ("import St from 'gi://St';",
                         "import * as Main from 'resource:///org/gnome/shell/ui/main.js';",
                         "import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';"):
                self.assertIn(line, source)
                source = source.replace(line, "")
            (folder / "phone-notifications.js").write_text(source)
            (folder / "test.js").write_text(self.SCRIPT)
            # PATH'te adb yok: Phones gerçek ağı dinlemez.
            done = subprocess.run((gjs, "-m", str(folder / "test.js")), capture_output=True,
                                  text=True, timeout=30, env={**os.environ, "PATH": name})
            calls = [line.split()[0] for line in log.read_text().splitlines()]
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            [True, False, 1], [False, True, 0], [False, True, 0], [True, False, 1]])
        # Kesme ile yeniden bağlanma arasında telefona hiçbir şey sorulmaz.
        self.assertEqual(calls[:3], ["--watch-notifications", "--disconnect", "--address"])
        self.assertEqual(sorted(calls[3:]), ["--label", "--watch-notifications"])


class EnhancementsTest(unittest.TestCase):
    def test_fuse_lru_and_forget(self):
        fake = FakePhone({"/sdcard/a.jpg": b"abc", "/sdcard/b.jpg": b"def"})
        fs = phone.FileSystem(-1, fake)
        with mock.patch.object(phone, "MAX_CACHE_ENTRIES", 2):
            fs._cache_info("/1", 999999.0, phone.Info(stat.S_IFREG, 1, 1))
            fs._cache_info("/2", 999999.0, phone.Info(stat.S_IFREG, 2, 1))
            fs._cache_info("/3", 999999.0, phone.Info(stat.S_IFREG, 3, 1))
            self.assertEqual(list(fs._infos.keys()), ["/2", "/3"])

        node_a = struct.unpack_from("<Q", fs._lookup(1, b"a.jpg\0"))[0]
        node_b = struct.unpack_from("<Q", fs._lookup(1, b"b.jpg\0"))[0]
        self.assertIn(node_a, fs._paths)
        self.assertIn(node_b, fs._paths)
        fs._forget(node_a, 1)
        self.assertNotIn(node_a, fs._paths)
        self.assertNotIn("/a.jpg", fs._ids)
        fs._forget(1, 10)
        self.assertIn(1, fs._paths)
        # Re-lookup assigns a fresh monotonically increasing node ID
        node_a2 = struct.unpack_from("<Q", fs._lookup(1, b"a.jpg\0"))[0]
        self.assertGreater(node_a2, node_b)

    def test_fuse_batch_forget_in_serve(self):
        fake = FakePhone({"/sdcard/a.jpg": b"abc"})
        ours, theirs = socket.socketpair()
        with ours, theirs:
            fs = phone.FileSystem(ours.fileno(), fake)
            node_a = struct.unpack_from("<Q", fs._lookup(1, b"a.jpg\0"))[0]
            payload = struct.pack("<IIQQ", 1, 0, node_a, 1)
            msg = phone.IN_HEADER.pack(phone.IN_HEADER.size + len(payload), phone.BATCH_FORGET, 1, 0, 0, 0, 0, 0) + payload
            thread = threading.Thread(target=fs.serve)
            thread.start()
            theirs.sendall(msg)
            theirs.shutdown(socket.SHUT_WR)
            thread.join(timeout=3)
            self.assertNotIn(node_a, fs._paths)

    def test_statfs_uses_posix_df(self):
        output = b"Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/fuse 120000 40000 80000 34% /sdcard\n"
        with mock.patch.object(phone, "open_service") as service:
            service.return_value.__enter__.return_value = FakeStream(output)
            self.assertEqual(phone.Phone("s").statfs("/sdcard"), (30000, 20000, 20000))
        self.assertIn("df -Pk ", service.call_args.args[1])

    def test_otp_extraction(self):
        self.assertEqual(phone.extract_otp("Banka", "Doğrulama kodunuz: 482910."), "482910")
        self.assertEqual(phone.extract_otp("Google", "G-123-456 is your verification code"), "123456")
        self.assertEqual(phone.extract_otp("Giriş", "Tek kullanımlık şifre 55 44 33"), "")
        self.assertEqual(phone.extract_otp("Giriş", "Tek kullanımlık şifre 554 433"), "554433")
        self.assertEqual(phone.extract_otp("Ödeme", "Onay kodunuz: 9482"), "9482")
        # Non-OTP messages must return empty
        self.assertEqual(phone.extract_otp("Fatura", "Toplam tutar 1500 TL son ödeme 12.05.2026"), "")
        self.assertEqual(phone.extract_otp("İletişim", "Bizi +905551234567 numarasından arayın"), "")
        self.assertEqual(phone.extract_otp("Toplantı", "Yarın 14:30'da görüşürüz"), "")
        self.assertEqual(phone.extract_otp("Kod", "Sipariş tutarı 2500 TL"), "")

    def test_rich_notifications_and_incoming_call(self):
        sms = record("com.google.android.apps.messaging", {
            "android.title": "String (Banka)",
            "android.text": "String (Doğrulama kodu: 739104)",
        }, created=100)
        call_lines = record("com.google.android.dialer", {
            "android.title": "String (Gelen arama)",
            "android.text": "String (Ayşe)",
        }, flags="ONGOING_EVENT|INSISTENT", created=200)
        call_lines = call_lines.replace("channel=x))", "channel=call category=call))")
        ongoing = record("com.spotify.music", {
            "android.title": "String (Şarkı)",
            "android.text": "String (Çalıyor)",
        }, flags="ONGOING_EVENT", created=300)
        dump = "\n".join([
            "Current Notification Manager state:",
            "  Notification List:",
            sms, call_lines, ongoing,
            "  mArchive=Archive (0 notifications)",
        ])
        found = phone.parse_notifications(dump, rich=True)
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["app"], "Telefon")
        self.assertTrue(found[0]["call"])
        self.assertEqual(found[1]["package"], "com.google.android.apps.messaging")
        self.assertEqual(found[1]["otp"], "739104")
        self.assertFalse(found[1]["call"])
        # Default (rich=False) preserves exact 6-key format
        plain = phone.parse_notifications(dump)
        self.assertEqual(set(plain[1].keys()), {"key", "app", "title", "text", "time", "once"})

    def test_status_parsing_and_cli(self):
        sample = (
            "Current Battery Service state:\n"
            "  AC powered: false\n"
            "  USB powered: false\n"
            "  Wireless powered: true\n"
            "  status: 2\n"
            "  level: 78\n"
            "---DF---\n"
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/fuse 100000 20000 80000 20% /sdcard\n"
            "---PWR---\n"
            "mWakefulness=Dozing\n"
        )
        parsed = phone.parse_status(sample)
        self.assertEqual(parsed, {
            "battery": 78,
            "charging": True,
            "storage_total_bytes": 100000 * 1024,
            "storage_avail_bytes": 80000 * 1024,
            "awake": False,
        })
        with mock.patch.object(phone, "status", return_value=parsed), \
                mock.patch("sys.stdout") as stdout:
            self.assertEqual(phone.main(["--status", "adb-RZ1-a"]), 0)
        stdout.write.assert_any_call(json.dumps(parsed))

    def test_open_url_dial_type_text_and_control(self):
        with mock.patch.object(phone, "connect", return_value="s"), \
                mock.patch.object(phone, "_run_exec") as exec_mock:
            phone.open_url("svc", "https://example.com/a?b=1")
            self.assertIn("android.intent.action.VIEW", exec_mock.call_args.args[1])
            with self.assertRaises(phone.PhoneError):
                phone.open_url("svc", "javascript:alert(1)")
            with self.assertRaises(phone.PhoneError):
                phone.open_url("svc", "file:///etc/passwd")
            with self.assertRaises(phone.PhoneError):
                phone.open_url("svc", "https://example.com\nid")

            self.assertEqual(phone.dial("svc", "+90 (555) 123-45 67"), "+905551234567")
            self.assertIn("tel:+905551234567", exec_mock.call_args.args[1])
            with self.assertRaises(phone.PhoneError):
                phone.dial("svc", "12")

            with self.assertRaises(phone.PhoneError):
                phone.type_text("svc", "   ")

            phone.control("svc", "wake")
            self.assertEqual(exec_mock.call_args.args[1], "input keyevent KEYCODE_WAKEUP")
            phone.control("svc", "ring")
            self.assertIn("SET_TIMER", exec_mock.call_args.args[1])
            with self.assertRaises(phone.PhoneError):
                phone.control("svc", "rm-rf")

    def test_type_text_reports_what_happened(self):
        def send(text, kind, focused, broken=lambda command: not command.isascii()):
            commands = []

            def run(_serial, command):
                commands.append(command)
                if command.startswith("getprop"):
                    return f"{kind}\n  mServedInputConnection={'Remote{}' if focused else 'null'}\n"
                if command.startswith("input text") and broken(command):
                    return "java.lang.NullPointerException: Attempt to get length of null array"
                return ""
            with mock.patch.object(phone, "connect", return_value="s"), \
                    mock.patch.object(phone, "_run_exec", side_effect=run):
                return phone.type_text("svc", text), commands[1:]

        self.assertEqual(send("merhaba dunya", "phone", True),
                         ("typed", ["input text merhaba%sdunya 2>&1"]))
        self.assertEqual(send("Işığı aç", "tv,nosdcard", True)[0], "plain")
        self.assertIn("Isigi%sac", send("Işığı aç", "tv,nosdcard", True)[1][-1])
        for text, focused in (("Işığı aç", True), ("merhaba", False)):
            result, commands = send(text, "phone", focused)
            self.assertEqual(result, "shared")
            self.assertIn("android.intent.action.SEND", commands[-1])
            self.assertIn(text, commands[-1])
        with self.assertRaisesRegex(phone.PhoneError, "yazı alanı"):
            send("merhaba", "tv", False)
        with self.assertRaises(phone.PhoneError):
            send("日本", "tv", True)

    def test_latest_photo_and_apps(self):
        with tempfile.TemporaryDirectory() as runtime:
            with mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime), \
                    mock.patch.object(phone, "connect", return_value="s"), \
                    mock.patch.object(phone, "_run_exec", return_value="/sdcard/DCIM/Camera/IMG_1.png\n"), \
                    mock.patch.object(phone.Phone, "stream", return_value=FakeStream(b"\x89PNGdata")):
                info = phone.latest_photo("adb-RZ1-a")
            self.assertEqual(info["name"], "IMG_1.png")
            self.assertEqual(info["mime"], "image/png")
            self.assertTrue(Path(info["path"]).is_file())

        with mock.patch.object(phone, "connect", return_value="s"), \
                mock.patch.object(phone, "_run_exec", return_value="package:com.whatsapp\npackage:com.ornek.app\npackage:com.whatsapp\n"):
            apps = phone.list_apps("adb-RZ1-a")
        self.assertEqual(apps, [
            {"package": "com.ornek.app", "name": "Ornek"},
            {"package": "com.whatsapp", "name": "WhatsApp"},
        ])

    def test_send_dir_and_progress(self):
        with self.assertRaises(phone.PhoneError):
            phone.resolve_send_dir("../etc")
        self.assertEqual(phone.resolve_send_dir("Pictures"), "/sdcard/Pictures")

        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder) / "doc.pdf"
            local.write_bytes(b"pdfbytes")
            with mock.patch.object(phone, "send_files", return_value=["/sdcard/Pictures/doc.pdf"]) as send, \
                    mock.patch("sys.stdout") as stdout:
                self.assertEqual(phone.main(["--send", "--dir", "Pictures", "adb-RZ1-a", str(local)]), 0)
            send.assert_called_once_with("adb-RZ1-a", [str(local)], remote_dir="/sdcard/Pictures")
            stdout.write.assert_any_call(json.dumps(["/sdcard/Pictures/doc.pdf"]))

            def fake_progress_send(_svc, _paths, remote_dir=phone.SEND_DIR, on_progress=None):
                on_progress(1, 1, "doc.pdf", 8, 8)
                return [f"{remote_dir}/doc.pdf"]

            with mock.patch.object(phone, "send_files", side_effect=fake_progress_send), \
                    mock.patch("sys.stdout") as stdout:
                self.assertEqual(
                    phone.main(["--send", "--progress", "--dir", "Documents", "adb-RZ1-a", str(local)]), 0)
            written = "".join(call.args[0] for call in stdout.write.call_args_list)
            self.assertIn('"type": "progress"', written)
            self.assertIn('"type": "done"', written)

    def test_watch_notifications_emits_and_stops(self):
        sample = (
            "Current Notification Manager state:\n"
            "  Notification List:\n"
            + record("com.whatsapp", {"android.title": "String (Ali)", "android.text": "String (Selam)"}, created=10)
            + "\n  mArchive=Archive (0 notifications)\n"
            "---BAT---\nlevel: 85\nstatus: 3\n"
            "---PWR---\nmWakefulness=Awake\n"
        )

        class StoppingStream(FakeStream):
            def recv(self, size):
                part = super().recv(size)
                if not self.data:
                    os.kill(os.getpid(), signal.SIGTERM)
                return part

        with mock.patch.object(phone, "connect", return_value="s"), \
                mock.patch.object(phone, "open_service") as service, \
                mock.patch("sys.stdout") as stdout:
            service.return_value.__enter__.return_value = StoppingStream(sample.encode())
            rc = phone.watch_notifications("adb-RZ1-a", interval=5)
        self.assertEqual(rc, 0)
        written = "".join(call.args[0] for call in stdout.write.call_args_list)
        line = json.loads(written.strip().splitlines()[0])
        self.assertEqual(line["type"], "update")
        self.assertEqual(line["battery"], 85)
        self.assertFalse(line["charging"])
        self.assertTrue(line["awake"])
        self.assertEqual(line["notifications"][0]["app"], "WhatsApp")


if __name__ == "__main__":
    unittest.main()
