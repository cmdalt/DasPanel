"""Arayüz testleri. Ekran yoksa atlanır (örneğin xvfb-run ile çalıştırın)."""

import json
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
    from gi.repository import Adw, GdkPixbuf, GLib, Gtk
    READY = Gtk.init_check()
except (ImportError, ValueError):
    READY = False

if READY:
    from atolye import catalog, components, cursor, gemset, profiles, settings, userphoto, winbuttons
    from atolye.ui import cursorpage, rows
    from atolye.ui.command import CommandDialog
    from atolye.ui.componentpage import ComponentPage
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

    def component_item(self, title):
        item = next(i for i in catalog.all_items() if i.title == title)
        if not settings.has_key(item.schema, item.key):
            self.skipTest("bileşenler derlenmemiş")
        settings.get_settings(item.schema).reset(item.key)
        return rows.build(item), settings.get_settings(item.schema)

    def test_panel_position_for_every_monitor(self):
        row, store = self.component_item("Konum")
        self.assertEqual(row.get_selected_item().get_string(), "Altta")
        store.set_string("panel-positions", '{"DEL-1": "LEFT"}')
        self.assertTrue(wait(lambda: row.get_selected_item().get_string() == "Solda"))
        row.set_selected(1)
        self.assertEqual(json.loads(store.get_string("panel-positions")),
                         {"DEL-1": "TOP", "0": "TOP"})
        store.reset("panel-positions")

    def test_component_takes_over(self):
        calls = []
        page = ComponentPage(self.window, components.PANEL)
        listed = {components.PANEL.uuid: {"state": 2.0, "type": 1.0},
                  components.PANEL.original: {"state": 1.0, "type": 2.0, "enabled": True}}

        def call(method, _signature, args, done):
            if method == "ListExtensions":
                done((listed,), None)
                return
            calls.append((method, *args))
            listed[args[0]] = {**listed[args[0]], "enabled": method == "EnableExtension",
                               "state": 1.0 if method == "EnableExtension" else 2.0}
            done((True,), None)

        page.toggle.service = mock.Mock(proxy=True, call=call)
        page.toggle.reload()
        self.assertFalse(page.toggle.row.get_active())
        self.assertTrue(page.toggle.row.get_sensitive())
        self.assertEqual(calls, [])
        page.toggle.row.set_active(True)
        self.assertEqual(calls, [("DisableExtension", components.PANEL.original),
                                 ("EnableExtension", components.PANEL.uuid)])
        self.assertTrue(page.toggle.row.get_active() and page.toggle.old.get_visible())

    def test_gesture_switch(self):
        self.window.show_page("input")
        row = next(w for w in children(self.window.stack.get_visible_child())
                   if isinstance(w, Adw.SwitchRow) and "parmak" in w.get_title())
        self.assertFalse(row.get_active())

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

    def test_app_gap(self):
        page = self.window.stack.get_child_by_name("panel")
        found = [r for r in children(page) if isinstance(r, Adw.SpinRow)
                 and r.get_title().startswith("Uygulama simgelerinin arası")]
        if not found:
            self.skipTest("panel şeması derlenmemiş")
        row, panel = found[0], settings.get_settings(catalog.PANEL)
        self.assertEqual((row.get_value(), row.get_adjustment().get_lower()), (32, 16))
        row.set_value(20)
        self.assertEqual(panel.get_int("appicon-margin"), 2)
        panel.set_int("appicon-padding", 0)  # kenar payı aynı kalır, aralık daralır
        self.assertEqual((row.get_value(), row.get_adjustment().get_lower()), (12, 8))
        self.assertEqual(panel.get_int("appicon-margin"), 2)
        panel.reset("appicon-padding")
        panel.reset("appicon-margin")
        self.assertEqual(row.get_value(), 32)

    def test_held_button_writes_twice(self):
        gsettings = settings.get_settings(catalog.IFACE)
        page = self.window.stack.get_child_by_name("appearance")
        row = next(r for r in children(page) if isinstance(r, Adw.SpinRow)
                   and r.get_title() == "İmleç boyutu")
        written = []
        handler = gsettings.connect("changed::cursor-size", lambda s, k: written.append(s.get_int(k)))
        for value in (32, 40, 48, 56, 64):
            row.set_value(value)
        self.assertEqual(written, [32])
        wait(lambda: len(written) == 2)
        self.assertEqual((written, row.get_value()), ([32, 64], 64))
        gsettings.disconnect(handler)
        gsettings.reset("cursor-size")
        self.assertEqual(row.get_value(), 24)

    def test_user_photo(self):
        if not settings.has_key(catalog.USER, "photo"):
            self.skipTest("kullanıcı şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.USER)
        page = self.window.stack.get_child_by_name("panel")
        row = next(r for r in children(page) if isinstance(r, Adw.ActionRow)
                   and r.get_title() == "Fotoğraf")
        avatar = next(w for w in children(row) if isinstance(w, Adw.Avatar))
        remove = next(b for b in children(row) if isinstance(b, Gtk.Button)
                      and b.get_label() == "Kaldır")
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": home}), \
                mock.patch.object(userphoto, "ACCOUNT", Path(home)):
            source = Path(home) / "dik.png"
            image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 300, 500)
            image.fill(0xff0000ff)
            image.savev(str(source), "png", [], [])
            name = userphoto.store(source)
            stored = GdkPixbuf.Pixbuf.new_from_file(str(userphoto.find(name)))
            self.assertEqual((stored.get_width(), stored.get_height()), (256, 256))
            gsettings.set_string("photo", name)
            self.assertIsNotNone(avatar.get_custom_image())
            remove.emit("clicked")
            self.assertEqual(gsettings.get_string("photo"), "")
            self.assertIsNone(avatar.get_custom_image())
            self.assertIsNone(userphoto.find("../dik.png"))
            source.write_text("resim değil")
            with self.assertRaises(ValueError):
                userphoto.store(source)

    def test_status_order(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "status-order"):
            self.skipTest("Mac düzeni şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.MAC_SCHEMA)
        page = self.window.stack.get_child_by_name("panel")
        row = next(r for r in children(page) if isinstance(r, Adw.ExpanderRow)
                   and r.get_title() == "Sağdaki simgelerin sırası")

        def shown():
            return [r.get_title() for r in children(row) if isinstance(r, Adw.ActionRow)
                    and r.get_title() != row.get_title()]
        down = next(b for b in children(row) if isinstance(b, Gtk.Button)
                    and b.get_tooltip_text() == "Wi-Fi: Aşağı taşı")
        down.emit("clicked")
        self.assertEqual(gsettings.get_strv("status-order")[:3], ["clock", "battery", "wifi"])
        self.assertEqual(shown()[:3], ["Tarih ve saat", "Pil", "Wi-Fi"])
        gsettings.reset("status-order")
        self.assertEqual(shown()[:3], ["Tarih ve saat", "Wi-Fi", "Pil"])

    def test_rows_follow_panel_layout(self):
        if not settings.has_key(catalog.PANEL, "atolye-merged"):
            self.skipTest("panel şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.PANEL)
        page = self.window.stack.get_child_by_name("panel")
        rows = {r.get_title(): r for r in children(page) if isinstance(r, Adw.PreferencesRow)}
        split = [item.title for item in catalog.all_items() if item.panels == "split"]
        self.assertIn("Uzunluk", split)

        def shown():
            return {rows[title].get_visible() for title in split}
        before = page.toggle.status
        try:
            page.toggle._apply(components.Status(on=True))
            self.assertEqual(shown(), {False})
            self.assertTrue(rows["Konum"].get_visible())
            self.assertTrue(rows["Grubun yeri"].get_visible())
            gsettings.set_boolean("atolye-merged", False)
            self.assertEqual(shown(), {True})
            self.assertFalse(rows["Grubun yeri"].get_visible())
            gsettings.reset("atolye-merged")
            self.assertEqual(shown(), {False})
            page.toggle._apply(components.Status(on=False))  # panel kapalıyken üst çubuk ayrıdır
            self.assertEqual(shown(), {True})
        finally:
            gsettings.reset("atolye-merged")
            page.toggle._apply(before)

    def test_mac_group(self):
        page = self.window.stack.get_child_by_name("panel")
        titles = [r.get_title() for r in children(page) if isinstance(r, Adw.PreferencesRow)]
        self.assertIn("Mac düzenini kullan", titles)
        self.assertIn("Başlat menüsünü kullan", titles)
        self.assertIn("Durum simgelerinin arası (piksel)", titles)
        old = [r for r in children(page) if isinstance(r, Adw.ActionRow)
               and r.get_title().endswith("hâlâ kurulu")]
        self.assertFalse(any(r.get_visible() for r in old))
        if settings.has_key(catalog.MAC_SCHEMA, "bar-height"):
            self.assertIn("Denetim Merkezi", titles)

    def test_update_while_running(self):
        self.window.check_version()
        self.assertFalse(self.window.updated.get_revealed())
        with mock.patch("atolye.ui.window.installed_version", return_value="99.0"):
            self.window.check_version()
        self.assertTrue(self.window.updated.get_revealed())
        self.assertIn("99.0", self.window.updated.get_title())
        self.window.check_version()
        self.assertFalse(self.window.updated.get_revealed())

    def test_cursor_page(self):
        page = self.window.stack.get_child_by_name("cursor")
        before = page.picture.get_paintable()
        page.shapes["drop"][0].set_active(True)
        page._change("size", 56)
        self.assertTrue(wait(lambda: not page.pending))
        self.assertIsNot(page.picture.get_paintable(), before)
        self.assertEqual((page.design.shape, page.design.size), ("drop", 56))
        page.gsettings.set_string("cursor-theme", "Eski")
        with mock.patch.dict(os.environ, HOME=self.folder.name):
            page._apply()
            self.assertTrue(wait(lambda: page.back.get_visible()))
        self.assertTrue(Path(self.folder.name, "icons/Atolye-imlec-1/cursors/default").is_file())
        self.assertEqual(page.gsettings.get_int("cursor-size"), 56)
        cursor.restore(page.gsettings)
        self.assertEqual(page.gsettings.get_string("cursor-theme"), "Eski")
        self.assertFalse(page.back.get_visible())
        page.gsettings.reset("cursor-theme")

    def test_cursor_set(self):
        page = self.window.stack.get_child_by_name("cursor")
        page.shapes["drop"][0].set_active(True)
        page._change("color", (1.0, 0.5, 0.0))
        self.assertTrue(wait(lambda: not page.pending))
        self.assertFalse(page.set_group.get_visible())
        page.shapes["gem"][0].set_active(True)
        self.assertTrue(wait(lambda: not page.pending))
        self.assertTrue(page.set_group.get_visible())
        self.assertEqual(sorted(cursorpage.SET), sorted(gemset.CURSORS.keys() | {"wait", "progress"}))
        for got, expected in zip(page.design.color, gemset.LOOK["color"]):
            self.assertAlmostEqual(got, expected, 2)
        self.assertAlmostEqual(page.design.outline_width, 1.3)
        page.shapes["drop"][0].set_active(True)
        self.assertTrue(wait(lambda: not page.pending))
        self.assertAlmostEqual(page.design.color[1], 0.5, 2)
        self.assertEqual(page.design.outline_width, 0)

    def test_button_page(self):
        page = self.window.stack.get_child_by_name("buttons")
        config = Path(self.folder.name, "config")
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(config)), \
                mock.patch.object(winbuttons, "has_flatpak", lambda: False):
            for index in range(len(winbuttons.PRESETS)):
                page._use(index)
            page._use(0)
            self.assertEqual(len(page.editor), 3)
            bar = page.bars[0]
            names = [c.get_css_classes()[0] for c in children(bar.get_start_widget())
                     if isinstance(c, Gtk.Button)]
            self.assertEqual(names, ["close", "minimize", "maximize"])
            page._change("left", False)
            page._change("show_maximize", False)
            self.assertTrue(wait(lambda: not page.pending))
            self.assertIsNone(bar.get_start_widget())
            page._apply()
            self.assertTrue(wait(page.apply_button.get_sensitive))
            self.assertTrue(page.back.get_visible())
            self.assertEqual(page.gsettings.get_string("button-layout"), "appmenu:minimize,close")
            page._restore()
            self.assertFalse(page.back.get_visible())
            self.assertIsNone(page.gsettings.get_user_value("button-layout"))

    def test_button_css_is_valid(self):
        errors = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error", lambda _p, _s, error: errors.append(error.message))
        for _label, design in winbuttons.PRESETS:
            provider.load_from_string(winbuttons.css(design, 4))
        self.assertEqual(errors, [])

    def test_create_extension(self):
        page = self.window.stack.get_child_by_name("developer")
        page.shell_major = lambda: 48
        page.name.set_text("Deneme")
        page.uuid.set_text("deneme@ornek")
        page._create()
        path = Path(self.folder.name, "gnome-shell/extensions/deneme@ornek/extension.js")
        self.assertTrue(path.exists())
