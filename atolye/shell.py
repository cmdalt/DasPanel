"""Çalışan GNOME Shell ile D-Bus üzerinden konuşur."""

import re

from gi.repository import Gio, GLib

from .components import ACTIVE, ERROR, OUT_OF_DATE, TYPE_USER  # noqa: F401

BUS = "org.gnome.Shell.Extensions"
PATH = "/org/gnome/Shell/Extensions"

STATES = {
    1: "Etkin", 2: "Kapalı", 3: "Hata", 4: "Bu GNOME sürümüyle uyumsuz",
    5: "İndiriliyor", 6: "Kapalı", 7: "Kapatılıyor", 8: "Açılıyor", 99: "Kaldırıldı",
}


class ExtensionService:
    """on_ready(service, hata) ile sonuçlanan, eşzamansız vekil."""

    def __init__(self, on_ready, on_changed):
        self.proxy = None
        self.on_changed = on_changed

        def ready(_source, result):
            try:
                proxy = Gio.DBusProxy.new_for_bus_finish(result)
            except GLib.Error as error:
                on_ready(self, error.message)
                return
            if proxy.get_name_owner() is None:
                on_ready(self, "GNOME Shell çalışmıyor.")
                return
            self.proxy = proxy
            proxy.connect("g-signal", self._signal)
            on_ready(self, None)

        Gio.DBusProxy.new_for_bus(Gio.BusType.SESSION, Gio.DBusProxyFlags.NONE, None,
                                  BUS, PATH, BUS, None, ready)

    def _signal(self, _proxy, _sender, name, _parameters):
        if name == "ExtensionStateChanged":
            self.on_changed()

    def call(self, method, signature, args, done):
        """done(sonuç, hata) çağrılır."""
        def finished(proxy, result):
            try:
                value = proxy.call_finish(result).unpack()
            except GLib.Error as error:
                done(None, error.message)
            else:
                done(value, None)
        self.proxy.call(method, GLib.Variant(signature, args) if signature else None,
                        Gio.DBusCallFlags.NONE, -1, None, finished)

    def shell_major(self):
        value = self.proxy.get_cached_property("ShellVersion") if self.proxy else None
        return parse_major(value.unpack()) if value else None


def parse_major(text):
    match = re.search(r"\d+", text or "")
    return int(match.group()) if match else None


def nested_argv(major):
    """Eklenti denemek için pencere içinde ayrı bir GNOME Shell açan komut.

    GNOME 49 ve sonrasında --devkit kullanılır; Debian'da mutter-dev-bin paketi gerekir.
    """
    if major and major >= 49:
        return ("dbus-run-session", "gnome-shell", "--devkit")
    return ("dbus-run-session", "gnome-shell", "--nested", "--wayland")
