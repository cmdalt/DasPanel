"""Bir komutu çalıştırıp çıktısını canlı gösteren pencere."""

import codecs
import shlex

from gi.repository import Adw, Gio, GLib, Gtk


class CommandDialog(Adw.Dialog):
    """Komut sürerken kapatılamaz: yarıda kesilen apt paket sistemini bozabilir."""

    def __init__(self, title, argv, on_done):
        super().__init__(title=title, content_width=640, content_height=440)
        self.on_done = on_done
        self.buffer = Gtk.TextBuffer()
        view = Gtk.TextView(buffer=self.buffer, editable=False, cursor_visible=False,
                            monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            css_classes=["log"])
        self.scroll = Gtk.ScrolledWindow(child=view, vexpand=True)
        self.banner = Adw.Banner(title="Çalışıyor…", revealed=True)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.banner)
        content.append(self.scroll)
        toolbar = Adw.ToolbarView(content=content)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self.set_can_close(False)
        self._append("$ " + shlex.join(argv) + "\n\n")
        launcher = Gio.SubprocessLauncher.new(
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        try:
            self.process = launcher.spawnv(argv)
        except GLib.Error as error:
            self._append(error.message + "\n")
            self._finish(False, "Komut başlatılamadı")
            return
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.stream = self.process.get_stdout_pipe()
        self._read()

    def _append(self, text):
        self.buffer.insert(self.buffer.get_end_iter(), text)

        def to_end():
            adjustment = self.scroll.get_vadjustment()
            adjustment.set_value(adjustment.get_upper())
            return GLib.SOURCE_REMOVE
        GLib.idle_add(to_end)

    def _read(self):
        self.stream.read_bytes_async(4096, GLib.PRIORITY_DEFAULT, None, self._received)

    def _received(self, stream, result):
        try:
            data = stream.read_bytes_finish(result).get_data() or b""
        except GLib.Error:
            data = b""
        self._append(self.decoder.decode(data, final=not data))
        if data:
            self._read()
        else:
            self.process.wait_async(None, self._exited)

    def _exited(self, process, result):
        process.wait_finish(result)
        code = process.get_exit_status() if process.get_if_exited() else -1
        messages = {0: "Tamamlandı", 126: "Yetki verilmedi, işlem yapılmadı",
                    127: "Yetki alınamadı ya da komut bulunamadı"}
        self._finish(code == 0, messages.get(code, f"Başarısız oldu (çıkış kodu {code})"))

    def _finish(self, success, message):
        self.banner.set_title(message)
        self.set_can_close(True)
        self.on_done(success)
