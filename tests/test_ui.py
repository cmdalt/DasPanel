"""Arayüz testleri. Ekran yoksa atlanır (örneğin xvfb-run ile çalıştırın)."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["GSETTINGS_BACKEND"] = "memory"

import gi  # noqa: E402

try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
    READY = Gtk.init_check()
except (ImportError, ValueError):
    READY = False

if READY:
    from atolye import catalog, profiles, settings
    from atolye.ui import rows
    from atolye.ui.command import CommandDialog
    from atolye.ui.window import Window


def wait(condition, seconds=5):
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.005)
    return condition()


def children(widget):
    child = widget.get_first_child()
    while child:
        yield child
        yield from children(child)
        child = child.get_next_sibling()


@unittest.skipUnless(READY, "ekran yok")
class Ui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        patch = mock.patch.dict(os.environ, XDG_DATA_HOME=cls.folder.name)
        patch.start()
        cls.addClassCleanup(patch.stop)
        rows.load_css()
        cls.window = Window(None)
        cls.window.present()

    def item(self, key, schema=None):
        return next(i for i in catalog.all_items()
                    if i.key == key and schema in (None, i.schema))

    def test_every_page_opens(self):
        for name, _ in self.window.names:
            self.window.show_page(name)
            self.assertEqual(self.window.stack.get_visible_child_name(), name)

    def test_every_available_item_has_a_row(self):
        for item in catalog.all_items():
            self.assertEqual(rows.build(item) is not None,
                             settings.has_key(item.schema, item.key), item.id)

    def test_opening_does_not_change_settings(self):
        profiles.reset_all()
        for item in catalog.all_items():
            rows.build(item)
        changed = [k for k, v in profiles.snapshot()["settings"].items() if v is not None]
        self.assertEqual(changed, [])

    def test_combo_writes_and_follows(self):
        iface = settings.get_settings(catalog.IFACE)
        row = rows.build(self.item("color-scheme"))
        row.set_selected(1)
        self.assertEqual(iface.get_string("color-scheme"), "prefer-dark")
        iface.set_string("color-scheme", "default")
        self.assertTrue(wait(lambda: row.get_selected() == 0))

    def test_unknown_theme_is_kept(self):
        iface = settings.get_settings(catalog.IFACE)
        iface.set_string("icon-theme", "KuruluOlmayan")
        row = rows.build(self.item("icon-theme"))
        self.assertEqual(row.get_selected_item().get_string(), "KuruluOlmayan")
        self.assertEqual(iface.get_string("icon-theme"), "KuruluOlmayan")

    def test_mac_keys(self):
        source = settings.get_settings(catalog.INPUT)
        source.set_strv("xkb-options", ["caps:escape", "ctrl:swap_lwin_lctl"])
        left, right = (rows.build(i) for i in catalog.all_items() if i.kind == "xkb")
        self.assertEqual(left.get_selected(), 1)
        self.assertEqual(left.get_subtitle(), "⌃ = Super   ⌥ = Alt   ⌘ = Ctrl")
        right.set_selected(1)
        left.set_selected(2)
        self.assertEqual(source.get_strv("xkb-options"),
                         ["caps:escape", "altwin:ctrl_rwin", "altwin:swap_lalt_lwin"])
        self.assertTrue(wait(lambda: left.get_subtitle() == "⌃ = Ctrl   ⌥ = Super   ⌘ = Alt"))
        left.set_selected(0)
        right.set_selected(0)
        self.assertEqual(source.get_strv("xkb-options"), ["caps:escape"])
        source.reset("xkb-options")

    def test_window_buttons(self):
        wm = settings.get_settings(catalog.WM)
        wm.set_string("button-layout", "appmenu:close")
        row = rows.build(self.item("button-layout"))
        minimize = next(w for w in children(row) if isinstance(w, Adw.SwitchRow))
        minimize.set_active(True)
        self.assertEqual(wm.get_string("button-layout"), "appmenu:minimize,close")

    def test_spin(self):
        row = rows.build(self.item("text-scaling-factor"))
        row.set_value(1.25)
        self.assertEqual(settings.get_settings(catalog.IFACE).get_double("text-scaling-factor"), 1.25)

    def test_accent(self):
        item = self.item("accent-color")
        if not settings.has_key(item.schema, item.key):
            self.skipTest("GNOME 47 öncesi")
        row = rows.build(item)
        dots = [w for w in children(row) if isinstance(w, Gtk.ToggleButton)]
        dots[2].set_active(True)
        self.assertEqual(settings.get_settings(item.schema).get_string(item.key), "green")

    def run_command(self, argv):
        result = []
        dialog = CommandDialog("t", argv, result.append)
        dialog.present(self.window)
        self.assertTrue(wait(lambda: result))
        self.assertTrue(dialog.get_can_close())
        buffer = dialog.buffer
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        dialog.force_close()
        return result[0], text, dialog.banner.get_title()

    def test_command_dialog(self):
        ok, text, _ = self.run_command(("printf", "bir\\n\\niki ğ"))
        self.assertTrue(ok)
        self.assertIn("bir\n\niki ğ", text)
        ok, _, title = self.run_command(("sh", "-c", "exit 126"))
        self.assertFalse(ok)
        self.assertIn("Yetki verilmedi", title)
        self.assertFalse(self.run_command(("olmayan-komut-atolye",))[0])

    def test_running_command_cannot_be_closed(self):
        result = []
        dialog = CommandDialog("t", ("sleep", "0.3"), result.append)
        self.assertFalse(dialog.get_can_close())
        wait(lambda: result)
        self.assertTrue(dialog.get_can_close())

    def test_boot_page(self):
        page = self.window.stack.get_child_by_name("boot")
        self.assertTrue(page.frames)
        page._change("style", "gif")
        self.assertTrue(wait(lambda: page.gif.get_visible() and not page.frames))
        self.assertIn("GIF", page.problem.get_label())
        self.assertFalse(page.install_button.get_sensitive())
        page._change("style", "wave")
        page._change("seconds", 2.0)
        self.assertTrue(wait(lambda: len(page.frames) == 50))
        self.assertFalse(page.problem.get_visible())
        page._show_frame()
        self.assertIsNotNone(page.picture.get_paintable())

    def test_create_extension(self):
        page = self.window.stack.get_child_by_name("developer")
        page.shell_major = lambda: 48
        page.name.set_text("Deneme")
        page.uuid.set_text("deneme@ornek")
        page._create()
        path = Path(self.folder.name, "gnome-shell/extensions/deneme@ornek/extension.js")
        self.assertTrue(path.exists())
