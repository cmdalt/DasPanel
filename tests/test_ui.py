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
    from atolye import catalog, components, cursor, gemset, profiles, settings, shell, userphoto, winbuttons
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


class FakeService:
    """Açık oturumun GNOME Shell'i yerine geçer: sonuç oradaki eklentilere bağlı olmaz,
    testler de oturumdaki eklentileri açıp kapatamaz. Başta bütün bileşenler kapalıdır."""

    extensions = {}
    calls = []

    @classmethod
    def reset(cls):
        cls.calls.clear()
        cls.extensions.clear()
        for name in ("PANEL", "MAC", "TOPBAR", "START", "GESTURES", "TERMINAL", "WINDOWS"):
            uuid = getattr(components, name).uuid
            cls.extensions[uuid] = {"uuid": uuid, "name": name, "state": 2.0, "type": 1.0,
                                    "enabled": False}

    def __init__(self, on_ready, _on_changed):
        self.proxy = None

        def ready():
            self.proxy = True
            on_ready(self, None)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(ready)

    def call(self, method, _signature, args, done):
        if method == "ListExtensions":
            done((self.extensions,), None)
            return
        self.calls.append((method, *args))
        if method in ("EnableExtension", "DisableExtension"):
            enabled = method == "EnableExtension"
            self.extensions[args[0]].update(enabled=enabled, state=1.0 if enabled else 2.0)
        done((True,), None)

    def shell_major(self):
        return 48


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
        FakeService.reset()
        patch = mock.patch.object(shell, "ExtensionService", FakeService)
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

    def test_ctrl_alt_switch(self):
        source = settings.get_settings(catalog.INPUT)
        source.set_strv("xkb-options", ["caps:escape", "altwin:ctrl_rwin", "ctrl:swap_lwin_lctl"])
        items = catalog.all_items()
        swap = rows.build(next(i for i in items if i.kind == "xkb-switch"))
        left = rows.build(next(i for i in items if i.kind == "xkb"))
        self.assertFalse(swap.get_active())
        swap.set_active(True)
        self.assertEqual(source.get_strv("xkb-options"),
                         ["caps:escape", "altwin:ctrl_rwin", "ctrl:swap_lalt_lctl"])
        self.assertTrue(wait(lambda: left.get_selected() == 3))
        left.set_selected(1)  # başka bir seçim anahtarı kapatır, seçimin kendisi korunur
        self.assertTrue(wait(lambda: not swap.get_active()))
        self.assertIn("ctrl:swap_lwin_lctl", source.get_strv("xkb-options"))
        swap.set_active(True)
        swap.set_active(False)
        self.assertEqual(source.get_strv("xkb-options"), ["caps:escape", "altwin:ctrl_rwin"])
        source.reset("xkb-options")

    def component_item(self, title):
        item = next(i for i in catalog.all_items() if i.title == title)
        if not settings.has_key(item.schema, item.key):
            self.skipTest("bileşenler derlenmemiş")
        settings.get_settings(item.schema).reset(item.key)
        return rows.build(item), settings.get_settings(item.schema)

    def test_panel_position_for_every_monitor(self):
        row, store = self.component_item("Ekrandaki konumu")
        self.assertEqual(row.get_selected_item().get_string(), "Altta")
        store.set_string("panel-positions", '{"DEL-1": "LEFT"}')
        self.assertTrue(wait(lambda: row.get_selected_item().get_string() == "Solda"))
        row.set_selected(2)
        self.assertEqual(json.loads(store.get_string("panel-positions")),
                         {"DEL-1": "RIGHT", "0": "RIGHT"})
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
        self.assertTrue(wait(row.get_sensitive))
        self.assertFalse(row.get_active())
        self.addCleanup(FakeService.reset)
        FakeService.calls.clear()
        row.set_active(True)
        row.set_active(False)
        self.assertEqual(FakeService.calls, [("EnableExtension", components.GESTURES.uuid),
                                             ("DisableExtension", components.GESTURES.uuid)])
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

    def test_macos_panel_page(self):
        page = self.window.stack.get_child_by_name("panel")
        titles = [r.get_title() for r in children(page) if isinstance(r, Adw.PreferencesRow)]
        names = dict(self.window.names)
        self.assertEqual((names["panel"], names["top-panel"]), ("Dock", "Top Panel"))
        top = [r.get_title() for r in children(self.window.stack.get_child_by_name("top-panel"))
               if isinstance(r, Adw.PreferencesRow)]
        for expected in ("Boyut", "Büyütme", "Ekrandaki konumu", "Başlat menüsünü kullan",
                         "Gelişmiş panel ayarları"):
            self.assertIn(expected, titles)
            self.assertNotIn(expected, top)
        for expected in ("Mac üst çubuğunu kullan", "Durum simgelerinin arasını ayarla",
                         "Saniyeyi göster"):
            self.assertIn(expected, top)
            self.assertNotIn(expected, titles)
        self.assertNotIn("macOS masaüstü düzeni", titles)
        first = self.window.stack.get_child_by_name("appearance")
        rows_first = [r for r in children(first) if isinstance(r, Adw.PreferencesRow)]
        self.assertEqual([r.get_title() for r in rows_first[:2]],
                         ["Atölye Panel kullan", "macOS masaüstü düzeni"])
        old = [r for r in rows_first if isinstance(r, Adw.ActionRow)
               and r.get_title().endswith("hâlâ kurulu")]
        self.assertEqual(len(old), 1)
        self.assertFalse(old[0].get_visible())
        if settings.has_key(catalog.MAC_SCHEMA, "bar-height"):
            self.assertIn("Denetim Merkezi", top)
            self.assertIn("Spotlight (Arama)", top)
            self.assertIn("Öğelerin yeri ve sırası", top)
        if settings.has_key(catalog.TOPBAR_SCHEMA, "icon-spacing"):
            self.assertIn("Durum simgelerinin arası (piksel)", top)
        # Ayarlar sayfaları sade ve macOS tarzında kalmalı
        # (üst çubuktaki 11 öğenin yeri açılır satırda, simgesi kendi bölümünde)
        self.assertLessEqual(len(titles) + len(top), 60)

    def test_topbar_order_and_spacing(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "bar-items") or \
                not settings.has_key(catalog.TOPBAR_SCHEMA, "icon-spacing"):
            self.skipTest("üst çubuk şemaları derlenmemiş")
        mac = settings.get_settings(catalog.MAC_SCHEMA)
        topbar = settings.get_settings(catalog.TOPBAR_SCHEMA)
        mac.reset("bar-items")
        topbar.reset("icon-spacing")
        row = rows.build(self.item("bar-items", catalog.MAC_SCHEMA))
        buttons = {b.get_tooltip_text(): b for b in children(row) if isinstance(b, Gtk.Button)}

        def names(area):
            return [entry.split(":")[1] for entry in mac.get_strv("bar-items")
                    if entry.startswith(area)]

        self.assertTrue(buttons["Pil: Sağ"].get_active())
        self.assertFalse(buttons["Pil: Yukarı taşı"].get_sensitive())
        buttons["Pil: Aşağı taşı"].emit("clicked")
        self.assertEqual(names("right"),
                         ["wifi", "battery", "search", "clock", "control-center", "shutdown"])
        buttons["Tarih ve saat: Orta"].set_active(True)
        self.assertEqual(names("center"), ["terminal", "clock"])
        self.assertTrue(buttons["Tarih ve saat: Yukarı taşı"].get_sensitive())
        self.assertFalse(buttons["Tarih ve saat: Aşağı taşı"].get_sensitive())
        buttons["Files: Sağ"].set_active(True)
        self.assertEqual(names("left"), ["devices", "timer", "github"])
        self.assertEqual(names("right")[-1], "files")
        mac.reset("bar-items")
        self.assertTrue(buttons["Files: Sol"].get_active())
        spacing_row = rows.build(self.item("icon-spacing", catalog.TOPBAR_SCHEMA))
        spacing_row.set_value(18)
        self.assertEqual(topbar.get_int("icon-spacing"), 18)
        topbar.reset("icon-spacing")

    def test_topbar_programs(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "bar-apps"):
            self.skipTest("Mac düzeni şeması derlenmemiş")
        mac = settings.get_settings(catalog.MAC_SCHEMA)
        for key in ("bar-apps", "bar-items"):
            mac.reset(key)
            self.addCleanup(mac.reset, key)

        def app(name, title):
            info = mock.Mock()
            info.get_id.return_value = name
            info.get_display_name.return_value = title
            info.get_icon.return_value = None
            return info

        def apps():
            return mac.get_value("bar-apps").unpack()

        def buttons(widget):
            return {b.get_tooltip_text() or b.get_label(): b for b in children(widget)
                    if isinstance(b, Gtk.Button)}

        installed = {"a.desktop": app("a.desktop", "A & B"), "c.desktop": app("c.desktop", "Cizim")}
        with mock.patch.object(rows, "_installed_apps", return_value=installed):
            row = rows.build(self.item("bar-apps", catalog.MAC_SCHEMA))
            order = rows.build(self.item("bar-items", catalog.MAC_SCHEMA))

            # Ekleme penceresi: arama ve seçim
            added = []
            dialog = rows._app_dialog(self.window, installed.values(), added.append)
            listing = next(w for w in children(dialog) if isinstance(w, Gtk.ListBox))
            search = next(w for w in children(dialog) if isinstance(w, Gtk.SearchEntry))
            search.set_text("ciz")
            search.emit("search-changed")
            found = [r for r in children(listing) if isinstance(r, Adw.ActionRow)]
            self.assertEqual([r.get_title() for r in found if r.get_child_visible()], ["Cizim"])
            listing.emit("row-activated", found[1])
            self.assertEqual(added, ["c.desktop"])

            with mock.patch.object(rows, "_app_dialog", lambda _p, options, add: [
                    add(option.get_id()) for option in options]):
                buttons(row)["Ekle…"].emit("clicked")
                buttons(row)["Ekle…"].emit("clicked")  # eklenenler yeniden sunulmaz
            self.assertEqual(apps(), [("a.desktop", ""), ("c.desktop", "")])

            icons = next(b for b in children(row) if isinstance(b, Gtk.MenuButton))
            buttons(icons.get_popover())["Ev"].emit("clicked")
            self.assertEqual(apps()[0], ("a.desktop", "atolye-menu-home"))
            buttons(row)["A & B: Programın kendi simgesi"].emit("clicked")
            self.assertEqual(apps()[0], ("a.desktop", ""))

            buttons(order)["Cizim: Yukarı taşı"].emit("clicked")
            self.assertEqual(mac.get_strv("bar-items")[4:6], ["left:c.desktop", "left:a.desktop"])
            buttons(order)["A & B: Sağ"].set_active(True)
            self.assertEqual(mac.get_strv("bar-items")[-1], "right:a.desktop")

            buttons(row)["A & B: Çıkar"].emit("clicked")
            self.assertEqual(apps(), [("c.desktop", "")])
            self.assertNotIn("right:a.desktop", mac.get_strv("bar-items"))
            self.assertNotIn("A & B: Sağ", buttons(order))
            self.assertIn("Cizim: Sol", buttons(order))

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

    def test_user_photo_widget(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "widget-photo"):
            self.skipTest("Mac düzeni şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.MAC_SCHEMA)
        page = self.window.stack.get_child_by_name("widgets")
        row = next(r for r in children(page) if isinstance(r, Adw.ActionRow)
                   and r.get_title() == "Fotoğraf kartı resmi")
        remove = next(b for b in children(row) if isinstance(b, Gtk.Button)
                      and b.get_label() == "Kaldır")
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": home}):
            source = Path(home) / "scenic.png"
            image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 500, 400)
            image.fill(0x2299aaff)
            image.savev(str(source), "png", [], [])
            from atolye import macos
            name = macos.store_widget_photo(source)
            gsettings.set_string("widget-photo", name)
            self.assertTrue(remove.get_visible())
            remove.emit("clicked")
            self.assertEqual(gsettings.get_string("widget-photo"), "")
            self.assertFalse(remove.get_visible())

    def test_menu_icon_picker(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "menu-icon-files"):
            self.skipTest("Mac düzeni şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.MAC_SCHEMA)
        row = rows.build(self.item("menu-icon-files", catalog.MAC_SCHEMA))
        button = next(b for b in children(row) if isinstance(b, Gtk.MenuButton))
        icons = {b.get_tooltip_text(): b for b in children(button.get_popover())
                 if isinstance(b, Gtk.Button)}
        remove = next(b for b in children(row) if isinstance(b, Gtk.Button)
                      and b.get_label() == "Varsayılan")
        self.assertFalse(remove.get_visible())
        icons["Ev"].emit("clicked")
        self.assertEqual(gsettings.get_string("menu-icon-files"), "atolye-menu-home")
        self.assertEqual(row.get_subtitle(), "Ev")
        icons["Klasör"].emit("clicked")
        self.assertIsNone(gsettings.get_user_value("menu-icon-files"))
        icons["Ev"].emit("clicked")
        remove.emit("clicked")
        self.assertEqual(gsettings.get_string("menu-icon-files"), "")

    def test_clock_icon_is_optional(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "menu-icon-clock"):
            self.skipTest("Mac düzeni şeması derlenmemiş")
        gsettings = settings.get_settings(catalog.MAC_SCHEMA)
        row = rows.build(self.item("menu-icon-clock", catalog.MAC_SCHEMA))
        preview = next(w for w in children(row) if w.has_css_class("menu-icon"))
        self.assertEqual((row.get_subtitle(), preview.get_visible()), ("Simge yok", False))
        gsettings.set_string("menu-icon-clock", "atolye-menu-clock")
        self.assertEqual((row.get_subtitle(), preview.get_visible()), ("Saat", True))
        gsettings.reset("menu-icon-clock")
        self.assertFalse(preview.get_visible())

    def test_magnification_switch(self):
        if not settings.has_key(catalog.PANEL, "animate-appicon-hover"):
            self.skipTest("panel şeması derlenmemiş")
        panel = settings.get_settings(catalog.PANEL)
        panel.set_string("animate-appicon-hover-animation-type", "SIMPLE")
        panel.set_boolean("animate-appicon-hover", False)
        page = self.window.stack.get_child_by_name("panel")
        row = next(r for r in children(page) if isinstance(r, Adw.SwitchRow)
                   and r.get_title() == "Büyütme")
        row.set_active(True)
        self.assertTrue(panel.get_boolean("animate-appicon-hover"))
        self.assertEqual(panel.get_string("animate-appicon-hover-animation-type"), "PLANK")
        panel.reset("animate-appicon-hover")
        panel.reset("animate-appicon-hover-animation-type")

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

    def test_windows_page_holds_settings_and_buttons(self):
        names = dict(self.window.names)
        self.assertEqual(names["windows"], "Windows")
        self.assertNotIn("buttons", names)
        page = self.window.stack.get_child_by_name("windows")
        page._use(0)  # hazır örnek seçilince tasarım bölümleri yine sonda kalmalı
        titles = [g.get_title() for g in children(page) if isinstance(g, Adw.PreferencesGroup)]
        self.assertEqual([t for t in titles if t], [
            "Başlık çubuğu", "Yerleşim ve odak", "Pencere düğmeleri", "Hazır örnekler",
            "Biçim", "Renkler", "Yerleşim"])

    def test_button_page(self):
        page = self.window.stack.get_child_by_name("windows")
        config = Path(self.folder.name, "config")
        page.gsettings.reset("button-layout")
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

    def test_terminal_page(self):
        if not settings.has_key(catalog.TERMINAL_SCHEMA, "opacity"):
            self.skipTest("terminal şeması derlenmemiş")
        self.window.show_page("terminal")
        self.assertEqual(self.window.stack.get_visible_child_name(), "terminal")
        page = self.window.stack.get_child_by_name("terminal")
        titles = [r.get_title() for r in children(page) if isinstance(r, Adw.PreferencesRow)]
        for expected in ("Terminal şeffaflığı ve bulanıklık", "Opaklık (%)",
                         "Arka plandaki terminal opaklığı (%)",
                         "Arka plan bulanıklığı (Blur)", "Bulanıklık yoğunluğu",
                         "Arka plan parlaklığı", "Yalnızca etkin pencerede bulanıklık",
                         "Tam ekranda opak yap"):
            self.assertIn(expected, titles)
        term = settings.get_settings(catalog.TERMINAL_SCHEMA)
        term.reset("opacity")
        term.reset("blur-radius")
        opacity_row = next(r for r in children(page) if isinstance(r, Adw.SpinRow)
                           and r.get_title() == "Opaklık (%)")
        radius_row = next(r for r in children(page) if isinstance(r, Adw.SpinRow)
                          and r.get_title() == "Bulanıklık yoğunluğu")
        opacity_row.set_value(70)
        radius_row.set_value(32)
        self.assertEqual(term.get_int("opacity"), 70)
        self.assertEqual(term.get_int("blur-radius"), 32)
        term.reset("opacity")
        term.reset("blur-radius")

    def test_timex_page(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "timex-end-action"):
            self.skipTest("timex şeması derlenmemiş")
        self.window.show_page("timex")
        self.assertEqual(self.window.stack.get_visible_child_name(), "timex")
        page = self.window.stack.get_child_by_name("timex")
        titles = [r.get_title() for r in children(page) if isinstance(r, Adw.PreferencesRow)]
        for expected in ("Üst çubukta Timer'ı göster", "Şeffaf görünüm",
                         "Kadran opaklığı (%)", "Ekranı kapla",
                         "Alt panel (Dock) kırmızı yanıp sönsün", "Alt panelin yanıp sönme hızı",
                         "Alarm sesi çal", "Alarm sesini tekrarla",
                         "Masaüstü bildirimi göster", "Süre dolunca"):
            self.assertIn(expected, titles)
        mac = settings.get_settings(catalog.MAC_SCHEMA)
        mac.reset("timex-transparent")
        mac.reset("timex-opacity")
        mac.reset("timex-flash-bottom-panel")
        mac.reset("timex-end-action")
        transparent_row = next(r for r in children(page) if isinstance(r, Adw.SwitchRow)
                               and r.get_title() == "Şeffaf görünüm")
        opacity_row = next(r for r in children(page) if isinstance(r, Adw.SpinRow)
                           and r.get_title() == "Kadran opaklığı (%)")
        self.assertFalse(mac.get_boolean("timex-transparent"))
        opacity_row.set_value(35)
        self.assertEqual(mac.get_int("timex-opacity"), 35)
        self.assertTrue(mac.get_boolean("timex-transparent"))
        transparent_row.set_active(False)
        self.assertFalse(mac.get_boolean("timex-transparent"))
        bottom_row = next(r for r in children(page) if isinstance(r, Adw.SwitchRow)
                          and r.get_title() == "Alt panel (Dock) kırmızı yanıp sönsün")
        bottom_row.set_active(False)
        self.assertFalse(mac.get_boolean("timex-flash-bottom-panel"))
        action_row = next(r for r in children(page) if isinstance(r, Adw.ComboRow)
                          and r.get_title() == "Süre dolunca")
        action_row.set_selected(1)
        self.assertEqual(mac.get_string("timex-end-action"), "logout-dialog")
        mac.reset("timex-transparent")
        mac.reset("timex-opacity")
        mac.reset("timex-flash-bottom-panel")
        mac.reset("timex-end-action")

    def test_widgets_page(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "widgets-locked"):
            self.skipTest("widget şeması derlenmemiş")
        self.window.show_page("widgets")
        self.assertEqual(self.window.stack.get_visible_child_name(), "widgets")
        page = self.window.stack.get_child_by_name("widgets")
        titles = [r.get_title() for r in children(page) if isinstance(r, Adw.PreferencesRow)]
        for expected in ("Masaüstünde widget'ları göster", "Widget'ları kilitle",
                         "Varsayılan konum", "Takvim widget'ını göster",
                         "Analog saat widget'ını göster", "Fotoğraf widget'ını göster",
                         "Fotoğraf kartı resmi", "Genişlik (piksel)", "Yükseklik (piksel)",
                         "Hava durumu widget'ını göster", "Posta kodu", "Ülke",
                         "Tahmin süresi", "Konum ve boyutları sıfırla"):
            self.assertIn(expected, titles)
        mac = settings.get_settings(catalog.MAC_SCHEMA)
        mac.reset("widgets-locked")
        mac.set_int("widget-calendar-x", 120)
        mac.set_int("widget-calendar-size", 220)
        postal = next(r for r in children(page) if isinstance(r, Adw.EntryRow)
                      and r.get_title() == "Posta kodu")
        postal.set_text(" 10115 ")
        postal.emit("apply")
        self.assertEqual(mac.get_string("weather-postal-code"), "10115")
        mac.reset("weather-postal-code")
        self.assertEqual(postal.get_text(), "")
        lock_row = next(r for r in children(page) if isinstance(r, Adw.SwitchRow)
                        and r.get_title() == "Widget'ları kilitle")
        lock_row.set_active(True)
        self.assertTrue(mac.get_boolean("widgets-locked"))
        reset_row = next(r for r in children(page) if isinstance(r, Adw.ActionRow)
                         and r.get_title() == "Konum ve boyutları sıfırla")
        reset_btn = next(b for b in children(reset_row) if isinstance(b, Gtk.Button)
                         and b.get_label() == "Sıfırla")
        reset_btn.emit("clicked")
        self.assertEqual(mac.get_int("widget-calendar-x"), -1)
        self.assertEqual(mac.get_int("widget-calendar-size"), 279)
        mac.reset("widgets-locked")

    def test_radio_stations_row(self):
        if not settings.has_key(catalog.MAC_SCHEMA, "radio-stations"):
            self.skipTest("radyo şeması derlenmemiş")
        mac = settings.get_settings(catalog.MAC_SCHEMA)
        mac.set_value("radio-stations", GLib.Variant("a(ss)", [("Klassik Radio", "http://h/k")]))
        page = self.window.stack.get_child_by_name("widgets")
        row = next(r for r in children(page) if isinstance(r, Adw.ExpanderRow)
                   and r.get_title() == "İstasyonlar")

        def click(tooltip):
            next(b for b in children(row) if isinstance(b, Gtk.Button)
                 and b.get_tooltip_text() == tooltip).emit("clicked")

        def names():
            return [name for name, _url in mac.get_value("radio-stations").unpack()]

        add = next(b for b in children(row) if isinstance(b, Gtk.Button)
                   and b.get_label() == "Ekle…")
        first = names()[0]
        for name in ("A & B", "C", "D", "E"):
            self.assertTrue(add.get_sensitive())
            saved = []
            with mock.patch.object(rows, "_station_dialog",
                                   lambda _parent, _station, save: saved.append(save)):
                add.emit("clicked")
            with self.assertRaises(ValueError):
                saved[0](name, "ftp://h/x")
            saved[0](name, f"http://h/{name[0]}")
        self.assertFalse(add.get_sensitive())
        click("A & B: Yukarı taşı")
        self.assertEqual(names(), ["A & B", first, "C", "D", "E"])
        click("C: Sil")
        self.assertEqual(names(), ["A & B", first, "D", "E"])

        dialog = rows._station_dialog(row, ("D", "http://h/D"), mock.Mock(side_effect=ValueError("hata")))
        next(b for b in children(dialog) if isinstance(b, Gtk.Button)
             and b.get_label() == "Kaydet").emit("clicked")
        self.assertTrue(any(isinstance(label, Gtk.Label) and label.get_label() == "hata"
                            and label.get_visible() for label in children(dialog)))
        dialog.force_close()
        mac.reset("radio-stations")
