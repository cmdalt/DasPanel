"""Ekran gerektirmeyen testler. Çalıştırma: GSETTINGS_BACKEND=memory python3 -m unittest"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

os.environ["GSETTINGS_BACKEND"] = "memory"

from atolye import catalog, components, macos, maintenance, menuicons, profiles, radio, scaffold, settings, shell, themes  # noqa: E402


class Buttons(unittest.TestCase):
    def test_round_trip(self):
        for minimize in (False, True):
            for maximize in (False, True):
                for left in (False, True):
                    parts = (minimize, maximize, left)
                    self.assertEqual(settings.parse_button_layout(
                        settings.build_button_layout(*parts)), parts)

    def test_gnome_default(self):
        self.assertEqual(settings.parse_button_layout("appmenu:close"), (False, False, False))
        self.assertEqual(settings.build_button_layout(False, False, False), "appmenu:close")


class Caps(unittest.TestCase):
    def test_keeps_other_options(self):
        options = ["compose:ralt", "ctrl:nocaps", "grp:alt_shift_toggle"]
        self.assertEqual(settings.current_caps(options), "ctrl:nocaps")
        self.assertEqual(settings.with_caps(options, "caps:escape"),
                         ["compose:ralt", "grp:alt_shift_toggle", "caps:escape"])
        self.assertEqual(settings.with_caps(options, ""),
                         ["compose:ralt", "grp:alt_shift_toggle"])


class MacKeys(unittest.TestCase):
    left, right = (i for i in catalog.all_items() if i.kind == "xkb")

    def test_replaces_only_its_own_options(self):
        managed = {v for v, _ in self.left.choices if v} | set(self.left.replaces)
        options = ["caps:escape", "altwin:swap_alt_win", "altwin:ctrl_rwin"]
        self.assertEqual(settings.with_option(options, managed, "ctrl:swap_lwin_lctl"),
                         ["caps:escape", "altwin:ctrl_rwin", "ctrl:swap_lwin_lctl"])
        self.assertEqual(settings.with_option(options, managed, ""),
                         ["caps:escape", "altwin:ctrl_rwin"])

    def test_groups_do_not_overlap(self):
        left = {v for v, _ in self.left.choices if v} | set(self.left.replaces)
        right = {v for v, _ in self.right.choices if v}
        self.assertFalse(left & right)
        self.assertFalse([o for o in left | right if settings.current_caps([o])])

    def test_every_left_choice_is_described(self):
        self.assertEqual({v for v, _ in self.left.choices}, set(settings.LEFT_KEYS))


class Catalog(unittest.TestCase):
    def test_ids_are_unique(self):
        # Bu iki anahtarın her birini birkaç satır yönetir (farklı seçenekler, parametreler).
        shared = ("xkb-options", "pipelines")
        ids = [item.id for item in catalog.all_items() if item.key not in shared]
        self.assertEqual(len(ids), len(set(ids)))

    def test_present_choices_are_valid(self):
        for item in catalog.all_items():
            if item.kind == "choice" and settings.has_key(item.schema, item.key):
                allowed = settings.allowed_values(item.schema, item.key)
                if allowed is not None:
                    self.assertLessEqual({v for v, _ in item.choices}, set(allowed), item.id)

    def test_missing_schema_is_not_fatal(self):
        self.assertFalse(settings.has_key("org.example.none", "key"))
        self.assertFalse(settings.has_key(catalog.IFACE, "no-such-key"))


class Components(unittest.TestCase):
    def info(self, state, kind=1, enabled=False):
        return {"state": float(state), "type": float(kind), "enabled": enabled}

    def test_status(self):
        panel = components.PANEL
        ours, old = panel.uuid, panel.original
        self.assertFalse(components.status(panel, {}).available)
        # Ayrı eklenti çalışırken bileşen açık olarak işaretli olsa da çalışmaz.
        both = {ours: self.info(1, enabled=True), old: self.info(1, 2, True)}
        self.assertEqual((components.status(panel, both).on, components.status(panel, both).separate),
                         (False, True))
        taken = {ours: self.info(1, enabled=True), old: self.info(2, 2)}
        status = components.status(panel, taken)
        self.assertTrue(status.on and status.removable and not status.separate)
        packaged = {ours: self.info(1), old: self.info(2, 1)}
        self.assertFalse(components.status(panel, packaged).removable)
        # Bu GNOME sürümünde çalışmayan ayrı eklenti engel değildir.
        stale = {ours: self.info(1), old: self.info(4, 2, True)}
        self.assertTrue(components.status(panel, stale).on)
        self.assertFalse(components.status(panel, taken, True).available)

    def test_monitors(self):
        self.assertEqual(components.read_monitors("{}", 48), 48)
        self.assertEqual(components.read_monitors("bozuk", 48), 48)
        self.assertEqual(components.read_monitors('{"DEL-1": 40, "1": 60}', 48), 40)
        self.assertEqual(json.loads(components.write_monitors('{"DEL-1": 40}', 52, 2)),
                         {"DEL-1": 52, "0": 52, "1": 52})

    def test_bar_layout(self):
        standard = [("left", "a"), ("left", "b"), ("center", "c"), ("right", "d")]
        self.assertEqual(components.bar_layout([], standard), standard)
        self.assertEqual(
            components.bar_layout(["right:a", "left:a", "top:b", "x", "left:y", "right:d"], standard),
            [("left", "b"), ("center", "c"), ("right", "a"), ("right", "d")])

    def test_app_gap(self):
        self.assertEqual(components.app_gap(8, 4), 32)
        for gap in range(16, 82, 2):
            self.assertEqual(components.app_gap(components.app_margin(gap, 4), 4), gap)
        self.assertEqual(components.app_margin(8, 4), 0)



class ShellBuild(unittest.TestCase):
    def setUp(self):
        self.root = components.directory()
        if not all((self.root / c.uuid).is_dir() for c in components.COMPONENTS):
            self.skipTest("önce tools/build_shell.py build/shell çalıştırılmalı")

    def test_components_are_complete(self):
        for component in components.COMPONENTS:
            folder = self.root / component.uuid
            data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual((data["uuid"], data["atolye-original"]),
                             (component.uuid, component.original))
            self.assertIsNotNone(settings.get_settings(component.schema))
            self.assertTrue(list(folder.glob("locale/tr/LC_MESSAGES/*.mo")))

    def test_window_places(self):
        script = """
            const {cascade, fitRect, readPlaces} = await import('%s');
            const main = {x: 0, y: 28, width: 1920, height: 1052};
            const side = {x: 1920, y: 0, width: 1280, height: 1024};
            const rect = (x, y, width, height) => ({x, y, width, height});
            const list = r => [r.x, r.y, r.width, r.height];
            const place = rect(100, 100, 800, 600);
            print(JSON.stringify([
                list(fitRect(place, [main, side])),
                list(fitRect(rect(-500, 100, 800, 600), [main])),    // bir kısmı dışarıda bırakılmış
                list(fitRect(rect(2000, 50, 800, 600), [main, side])),
                list(fitRect(rect(2000, 50, 800, 600), [main])),     // ikinci ekran çıkarılmış
                list(fitRect(rect(2000, 50, 4000, 3000), [main])),
                list(cascade(place, [])),
                list(cascade(place, [place, rect(132, 132, 5, 5)])),
                readPlaces('bozuk').size, readPlaces('[1]').size, readPlaces('null').size,
                [...readPlaces('{"a":{"x":1,"y":2,"width":3,"height":4},"b":{"x":1},"c":null}').keys()],
            ]));
        """ % (self.root / components.WINDOWS.uuid / "geometry.js").as_uri()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            [100, 100, 800, 600], [-500, 100, 800, 600], [2000, 50, 800, 600],
            [1120, 50, 800, 600], [0, 28, 1920, 1052],
            [100, 100, 800, 600], [164, 164, 800, 600], 0, 0, 0, ["a"]])

    def test_macos_dock_is_the_default(self):
        panel = settings.get_settings(components.PANEL.schema)
        self.assertFalse(panel.get_default_value("atolye-merged").unpack())
        self.assertTrue(panel.get_default_value("stockgs-keep-top-panel").unpack())
        self.assertEqual(panel.get_default_value("dot-style-focused").unpack(), "DOTS")
        self.assertFalse(panel.get_default_value("animate-appicon-hover").unpack())
        self.assertEqual(panel.get_default_value("global-border-radius").unpack(), 5)
        self.assertEqual(panel.get_default_value("panel-size").unpack(), 50)
        self.assertEqual(panel.get_default_value("panel-top-bottom-margins").unpack(), 8)
        self.assertTrue(panel.get_default_value("intellihide-hide-from-windows").unpack())
        self.assertEqual(panel.get_default_value("intellihide-behaviour").unpack(), "ALL_WINDOWS")
        self.assertEqual(panel.get_default_value("atolye-show-apps-index").unpack(), -1)
        panel_dir = self.root / components.PANEL.uuid
        self.assertIn("clipContainer._dtpPanel = this._dtpPanel",
                      (panel_dir / "intellihide.js").read_text(encoding="utf-8"))
        proximity_src = (panel_dir / "proximity.js").read_text(encoding="utf-8")
        self.assertIn("panel?.geom?.dynamic", proximity_src)
        self.assertIn("this._onRectChanged?.()", proximity_src)
        self.assertIn("'size-changed'", proximity_src)
        app_icons_src = (panel_dir / "appIcons.js").read_text(encoding="utf-8")
        self.assertIn("_isShowAppsIcon", app_icons_src)
        self.assertIn("makeDraggable", app_icons_src)
        panel_src = (panel_dir / "panel.js").read_text(encoding="utf-8")
        self.assertIn("Pos.SHOW_APPS_BTN", panel_src)
        taskbar_src = (panel_dir / "taskbar.js").read_text(encoding="utf-8")
        self.assertIn("_placeShowAppsIcon", taskbar_src)
        self.assertIn("atolye-show-apps-index", taskbar_src)
        mac = settings.get_settings(components.MAC.schema)
        for key in ("show-phone", "phone-notification-interval", "phone-muted-apps",
                    "phone-otp-copy", "phone-low-battery-alert", "phone-screenshot-autosave",
                    "phone-send-dir", "phone-dnd-sync", "phone-scrcpy-screen-off",
                    "phone-scrcpy-audio", "phone-scrcpy-stay-awake",
                    "show-github", "show-terminal", "github-user", "show-timex", "timex-sound", "timex-custom-minutes",
                    "timex-snooze-minutes", "timex-fullscreen", "timex-flash-bottom-panel",
                    "timex-flash-speed", "timex-sound-repeat", "timex-notify", "timex-end-action",
                    "show-dock-extras", "show-widgets",
                    "show-widget-timer", "widget-timer-size",
                    "widget-timer-x", "widget-timer-y",
                    "show-widget-calendar", "show-widget-clock", "show-widget-photo",
                    "widget-photo", "widgets-position", "widgets-locked",
                    "widget-calendar-size", "widget-clock-size",
                    "widget-photo-width", "widget-photo-height",
                    "widget-calendar-x", "widget-calendar-y",
                    "widget-clock-x", "widget-clock-y",
                    "widget-photo-x", "widget-photo-y"):
            self.assertTrue(settings.has_key(components.MAC.schema, key), key)
        for name, _ in catalog.BAR_ITEMS:
            self.assertTrue(settings.has_key(components.MAC.schema, f"menu-icon-{name}"), name)
            self.assertIn(f"menu-icon-{name}", menuicons.DEFAULTS)
        self.assertEqual({entry.split(":")[1] for entry in mac.get_default_value("bar-items").unpack()},
                         {name for name, _ in catalog.BAR_ITEMS})
        self.assertTrue(mac.get_default_value("show-widgets").unpack())
        self.assertFalse(mac.get_default_value("widgets-locked").unpack())
        self.assertEqual(mac.get_default_value("widget-calendar-size").unpack(), 279)
        self.assertEqual(mac.get_default_value("widget-clock-size").unpack(), 280)
        self.assertEqual(mac.get_default_value("widget-photo-width").unpack(), 640)
        self.assertEqual(mac.get_default_value("widget-photo-height").unpack(), 168)
        for coord in ("widget-calendar-x", "widget-calendar-y",
                      "widget-clock-x", "widget-clock-y",
                      "widget-photo-x", "widget-photo-y"):
            self.assertEqual(mac.get_default_value(coord).unpack(), -1)
        self.assertTrue(mac.get_default_value("show-timex").unpack())
        self.assertFalse(mac.get_default_value("timex-sound").unpack())
        self.assertEqual(mac.get_default_value("timex-custom-minutes").unpack(), 1)
        self.assertEqual(mac.get_default_value("timex-snooze-minutes").unpack(), 5)
        self.assertTrue(mac.get_default_value("timex-fullscreen").unpack())
        self.assertFalse(mac.get_default_value("timex-transparent").unpack())
        self.assertEqual(mac.get_default_value("timex-opacity").unpack(), 45)
        self.assertFalse(mac.get_default_value("timex-flash-bottom-panel").unpack())
        self.assertEqual(mac.get_default_value("timex-flash-speed").unpack(), "fast")
        self.assertFalse(mac.get_default_value("timex-sound-repeat").unpack())
        self.assertTrue(mac.get_default_value("timex-notify").unpack())
        self.assertEqual(mac.get_default_value("timex-end-action").unpack(), "none")
        timex_page = next(p for p in catalog.PAGES if p.name == "timex")
        timex_keys = {item.key for group in timex_page.groups for item in group.items}
        for key in ("show-timex", "timex-custom-minutes", "timex-snooze-minutes",
                    "timex-transparent", "timex-opacity",
                    "timex-fullscreen", "timex-flash-bottom-panel", "timex-flash-speed",
                    "timex-sound", "timex-sound-repeat", "timex-notify", "timex-end-action"):
            self.assertIn(key, timex_keys)
        widgets_page = next(p for p in catalog.PAGES if p.name == "widgets")
        widgets_keys = {item.key for group in widgets_page.groups for item in group.items}
        for key in ("show-widgets", "widgets-locked", "widgets-position",
                    "show-widget-calendar", "widget-calendar-size",
                    "show-widget-clock", "widget-clock-size",
                    "show-widget-photo", "widget-photo",
                    "widget-photo-width", "widget-photo-height",
                    "show-widget-timer", "widget-timer-size"):
            self.assertIn(key, widgets_keys)
        component_keys = {item.key for p in catalog.COMPONENT_PAGES for g in p.groups for item in g.items}
        self.assertNotIn("show-timex", component_keys)
        self.assertNotIn("show-widgets", component_keys)
        mac_dir = self.root / components.MAC.uuid
        timex_src = (mac_dir / "timex.js").read_text(encoding="utf-8")
        self.assertTrue((mac_dir / "timex.js").is_file())
        self.assertIn("atolye-timex-dock-alarm", timex_src)
        self.assertIn("DOCK_HOLD_FLAG", timex_src)
        self.assertIn("activateLogout", timex_src)
        self.assertIn("timex-end-action", timex_src)
        self.assertIn("./timer-alarm.js", timex_src)
        self.assertTrue((mac_dir / "timer-alarm.js").is_file())
        self.assertIn("./timer-view.js", timex_src)
        self.assertTrue((mac_dir / "timer-view.js").is_file())
        timer_view_src = (mac_dir / "timer-view.js").read_text(encoding="utf-8")
        self.assertIn("timex-transparent", timex_src)
        self.assertIn("timex-opacity", timex_src)
        self.assertIn("timex-transparent", timer_view_src)
        self.assertIn("timex-opacity", timer_view_src)
        self.assertIn("atolye-mac-timer-symbolic.svg", timex_src)
        self.assertTrue((mac_dir / "icons" / "atolye-mac-timer-symbolic.svg").is_file())
        mac_ext_src = (mac_dir / "extension.js").read_text(encoding="utf-8")
        self.assertIn("atolye-mac-timex", mac_ext_src)
        self.assertIn("addToStatusArea(TERMINAL, button, 0, 'center')", mac_ext_src)
        phone_page = next(p for p in catalog.PAGES if p.name == "phone")
        phone_keys = {item.key for group in phone_page.groups for item in group.items}
        for key in ("phone-notification-interval", "phone-muted-apps", "phone-otp-copy",
                    "phone-low-battery-alert", "phone-screenshot-autosave", "phone-send-dir",
                    "phone-dnd-sync", "phone-scrcpy-screen-off", "phone-scrcpy-audio",
                    "phone-scrcpy-stay-awake"):
            self.assertIn(key, phone_keys)
        self.assertEqual(mac.get_default_value("phone-notification-interval").unpack(), 10)
        self.assertTrue(mac.get_default_value("phone-otp-copy").unpack())
        self.assertTrue(mac.get_default_value("phone-low-battery-alert").unpack())
        self.assertFalse(mac.get_default_value("phone-screenshot-autosave").unpack())
        self.assertEqual(mac.get_default_value("phone-send-dir").unpack(), "Download")
        self.assertFalse(mac.get_default_value("phone-dnd-sync").unpack())
        self.assertFalse(mac.get_default_value("phone-scrcpy-screen-off").unpack())
        self.assertTrue(mac.get_default_value("phone-scrcpy-audio").unpack())
        self.assertTrue(mac.get_default_value("phone-scrcpy-stay-awake").unpack())
        self.assertTrue((mac_dir / "phone-menu.js").is_file())
        self.assertTrue((mac_dir / "phone-notifications.js").is_file())
        self.assertTrue((mac_dir / "icons" / "atolye-mac-phone-symbolic.svg").is_file())
        self.assertTrue((mac_dir / "icons" / "atolye-mac-devices-symbolic.svg").is_file())
        phone_menu_src = (mac_dir / "phone-menu.js").read_text(encoding="utf-8")
        self.assertIn("Son Fotoğrafı Kopyala", phone_menu_src)
        self.assertIn("atolye-phone-controls", phone_menu_src)
        self.assertIn("Telefon Ayarları…", phone_menu_src)
        phone_notif_src = (mac_dir / "phone-notifications.js").read_text(encoding="utf-8")
        self.assertIn("Kodu Kopyala", phone_notif_src)
        self.assertIn("watchNotifications", phone_notif_src)
        for name in ("sleep", "restart", "shutdown", "logout", "switch-user"):
            self.assertTrue((mac_dir / "icons" / f"atolye-session-{name}.svg").is_file())
        widgets_src = (mac_dir / "widgets.js").read_text(encoding="utf-8")
        self.assertIn("global.display.connectObject(\n            'workareas-changed'", widgets_src)
        self.assertIn("global.display.disconnectObject(this);", widgets_src)
        self.assertIn("pushModal", widgets_src)
        self.assertIn("SE_RESIZE", widgets_src)
        self.assertIn("widgets-locked", widgets_src)
        self.assertIn("ext.xBearing", widgets_src)
        self.assertIn("ext.yBearing", widgets_src)
        card_ctor = widgets_src.split("_createCard(", 1)[1].split("actor.add_child(content)", 1)[0]
        self.assertNotIn("clip_to_allocation: true", card_ctor)
        self.assertNotIn(
            "Main.layoutManager.connectObject(\n"
            "            'monitors-changed', () => this._schedulePosition(),\n"
            "            'workareas-changed'",
            widgets_src,
        )
        mac_css = (mac_dir / "stylesheet.css").read_text(encoding="utf-8")
        self.assertNotIn("atolye-timex-alarm", mac_css)
        self.assertIn("atolye-timex-dock-alarm", mac_css)
        self.assertIn("atolye-phone-recording", mac_css)
        self.assertIn("atolye-phone-controls", mac_css)
        self.assertIn("box-shadow: none;", mac_css)
        self.assertNotIn("0 8px 24px rgba(0,0,0,0.28)", mac_css)
        self.assertNotIn("0 14px 34px rgba(0,0,0,0.42)", mac_css)
        topbar_src = (self.root / components.TOPBAR.uuid / "extension.js").read_text(encoding="utf-8")
        self.assertIn("'timex'", topbar_src)

    def test_bar_layout_script(self):
        """Kabuk ile uygulama aynı yerleşimi hesaplar; eski ayarlar taşınır."""
        saved = ["right:files", "left:clock", "center:battery", "left:files", "top:wifi", "left:yok", "x",
                 "right:org.b.B.desktop"]
        apps = ["org.a.A.desktop", "org.b.B.desktop"]
        script = """
            const L = await import('%s');
            const flat = l => Object.entries(l).flatMap(([a, n]) => n.map(x => `${a}:${x}`));
            print(JSON.stringify([flat(L.readLayout([])), flat(L.readLayout(%s, %s)),
                L.fromOldSettings(['clock', 'wifi', 'battery'], true),
                L.fromOldSettings(['clock', 'wifi', 'battery'], false)]));
        """ % ((self.root / components.MAC.uuid / "bar-layout.js").as_uri(), json.dumps(saved), json.dumps(apps))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        default, custom, moved, centered = json.loads(done.stdout)
        mac = settings.get_settings(components.MAC.schema)
        self.assertEqual(default, mac.get_default_value("bar-items").unpack())
        standard = [tuple(entry.split(":")) for entry in default]
        self.assertEqual([tuple(entry.split(":")) for entry in custom],
                         components.bar_layout(saved, standard + [("left", app) for app in apps]))
        self.assertIn("left:org.a.A.desktop", custom)
        self.assertIn("right:org.b.B.desktop", custom)
        self.assertEqual(moved[:8], default[:5] + ["right:clock", "right:wifi", "right:battery"])
        self.assertEqual(centered[4:8], ["center:terminal", "center:clock", "right:wifi", "right:battery"])

    def test_github_repos(self):
        self.assertTrue((self.root / components.MAC.uuid / "icons" / "atolye-mac-github-symbolic.svg").is_file())
        script = """
            const G = await import('%s');
            const now = Date.parse('2026-12-27T12:00:00Z');
            const repos = G.parseRepos([
                {name: 'eski', html_url: 'https://github.com/a/eski', pushed_at: '2025-11-01T00:00:00Z',
                    archived: true},
                {name: 'yeni', html_url: 'https://github.com/a/yeni', pushed_at: '2026-12-27T10:00:00Z',
                    private: true, language: 'Python', stargazers_count: 2},
                {name: 'bos', html_url: 'https://github.com/a/bos', pushed_at: null},
                {name: 'kotu', html_url: 'file:///etc/passwd'},
            ]);
            print(JSON.stringify([
                repos.map(r => r.name), repos[0].private,
                repos.map(r => G.describeRepo(r, now)),
                ['ghp_x', 'github_pat_x', 'ghost', 'github'].map(G.isToken),
                G.timeAgo(now, now),
            ]));
        """ % (self.root / components.MAC.uuid / "github.js").as_uri()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        if "Soup" in done.stderr and "Typelib" in done.stderr:
            self.skipTest("libsoup yok")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            ["yeni", "eski", "bos"], True,
            ["Python · ★ 2 · 2 saat önce", "Arşiv · 1 yıl önce", ""],
            [True, True, False, False], "az önce"])

    def test_weather_widget(self):
        mac = settings.get_settings(components.MAC.schema)
        self.assertEqual(mac.get_default_value("weather-postal-code").unpack(), "")
        self.assertEqual(mac.get_default_value("weather-days").unpack(), "3")
        page = next(p for p in catalog.PAGES if p.name == "widgets")
        items = {item.key: item for group in page.groups for item in group.items}
        self.assertEqual(items["weather-postal-code"].kind, "text")
        for key in ("weather-days", "weather-country"):
            self.assertEqual([value for value, _ in items[key].choices],
                             settings.allowed_values(components.MAC.schema, key))

    @unittest.skipUnless(shutil.which("gjs"), "gjs yok")
    def test_weather_parsing(self):
        module = (self.root / components.MAC.uuid / "weather.js").as_uri()
        script = """
            const W = await import('%s');
            print(JSON.stringify([
                W.turkishProvince('34710'), W.turkishProvince('81000'), W.turkishProvince('82000'),
                W.turkishProvince('00100'), W.normalizePostalCode('GB', 'sw1a 1aa'),
                W.normalizePostalCode('NL', '1012 AB'), W.normalizePostalCode('DE', ' 10115 '),
                W.describe(0, false).icon, W.describe(63).text,
                W.parseForecast({current: {temperature_2m: 5, weather_code: 3, is_day: 1},
                    daily: {time: ['2026-12-25', '2026-12-26'], weather_code: [3, 61],
                        temperature_2m_max: [7, null], temperature_2m_min: [1, 2]}}).days.length,
                (() => {
                    const time = [], weather_code = [];
                    for (const date of ['2026-12-27', '2026-12-28']) {
                        for (let h = 0; h < 24; h++) {
                            time.push(`${date}T${String(h).padStart(2, '0')}:00`);
                            weather_code.push(date === '2026-12-27' && h >= 19 ? 61 : 2);
                        }
                    }
                    const f = W.parseForecast({
                        current: {time: '2026-12-27T15:45', temperature_2m: 7, weather_code: 2, is_day: 1},
                        hourly: {time, weather_code},
                        daily: {time: ['2026-12-27'], weather_code: [61],
                            temperature_2m_max: [8], temperature_2m_min: [5]}});
                    return [f.outlook, f.days[0].code, f.days[0].nightCode];
                })(),
            ]));
        """ % module
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        if "Soup" in done.stderr and "Typelib" in done.stderr:
            self.skipTest("libsoup yok")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            "İstanbul", "Düzce", None, None, "SW1A", "1012", "10115",
            "moon", "Yağmurlu", 1,
            ["Akşam yağmur bekleniyor", 2, 61]])

    @unittest.skipUnless(shutil.which("gjs"), "gjs yok")
    def test_timer_survives_the_session(self):
        mac = settings.get_settings(components.MAC.schema)
        self.assertEqual(mac.get_default_value("timex-saved").unpack(), ("idle", 0, 0))
        script = """
            const {packTimer: pack, unpackTimer: unpack} = await import('%s');
            const now = 1800000000000;
            const running = pack('running', 600000, 900, now);
            const paused = pack('paused', 90000, 900, now);
            print(JSON.stringify([
                unpack(running, now + 60000), unpack(running, now + 600000),
                unpack(running, now - 86400000), unpack(paused, now + 86400000),
                unpack(pack('idle', 0, 0, now), now), unpack(pack('alarm', 0, 900, now), now),
            ]));
        """ % (self.root / components.MAC.uuid / "timer-state.js").as_uri()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            {"state": "running", "remainingMs": 540000, "total": 900},
            {"state": "expired", "remainingMs": 0, "total": 900},
            {"state": "running", "remainingMs": 900000, "total": 900},   # saat geri alınmış
            {"state": "paused", "remainingMs": 90000, "total": 900},
            None, None])

    def test_radio_stations(self):
        mac = settings.get_settings(components.MAC.schema)
        default = mac.get_default_value("radio-stations").unpack()
        self.assertIn(mac.get_default_value("radio-station").unpack(), [url for _, url in default])
        self.assertEqual([radio.clean_station(*station) for station in default], default)
        page = next(p for p in catalog.PAGES if p.name == "widgets")
        items = {item.key: item for group in page.groups for item in group.items}
        self.assertEqual(items["radio-stations"].kind, "stations")
        self.assertEqual(radio.clean_station("  A  B ", " example.org/live "),
                         ("A B", "http://example.org/live"))
        self.assertEqual(radio.clean_station("", "https://www.example.org:8000/x")[0], "example.org")
        for bad in ("", "file:///etc/passwd", "http://", "http://a b/", "http://a:port/"):
            with self.assertRaises(ValueError, msg=bad):
                radio.clean_station("x", bad)
        stations = []
        for i in range(radio.MAX_STATIONS):
            stations = radio.with_station(stations, None, (str(i), f"http://h/{i}"))
        with self.assertRaises(ValueError):
            radio.with_station(stations, None, ("yeni", "http://h/yeni"))
        with self.assertRaises(ValueError):
            radio.with_station(stations, 1, ("kopya", "http://h/0"))
        self.assertEqual(radio.with_station(stations, 1, ("ad", "http://h/1"))[1][0], "ad")
        source = (self.root / components.MAC.uuid / "radio.js").read_text(encoding="utf-8")
        self.assertIn(f"MAX_STATIONS = {radio.MAX_STATIONS};", source)

    @unittest.skipUnless(shutil.which("gjs"), "gjs yok")
    def test_radio_parsing(self):
        module = (self.root / components.MAC.uuid / "radio.js").as_uri()
        script = """
            const R = await import('%s');
            print(JSON.stringify([
                R.parseTitle('Georg Philipp Telemann - Suite - Aria', 'Klassik Radio'),
                R.parseTitle('Klassik Radio', 'klassik radio'), R.parseTitle(' - '), R.parseTitle(null),
                R.parseTitle('Haberler'),
                R.isStreamUrl('file:///x'), R.isStreamUrl('https://h/x'),
                R.isPlaylist('http://h/a.pls?x=1'), R.isPlaylist('http://h/a.m3u8'),
                R.parsePlaylist('[playlist]\\nFile1=http://h/a\\nTitle1=x'),
                R.parsePlaylist('#EXTM3U\\r\\nhttps://h/b\\r\\n'), R.parsePlaylist('yok'),
            ]));
        """ % module
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run(("gjs", "-m", str(path)), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [
            {"title": "Suite - Aria", "artist": "Georg Philipp Telemann"}, None, None, None,
            {"title": "Haberler", "artist": ""}, False, True, True, False,
            "http://h/a", "https://h/b", None])

    def test_menu_icons(self):
        for name, _ in menuicons.BUILTIN:
            self.assertTrue(menuicons.builtin_path(name).is_file(), name)
        head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"'
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": home}):
            source = Path(home) / "simge.svg"

            def store(text):
                source.write_text(text, encoding="utf-8")
                name = menuicons.store(source)
                path = menuicons.find("menu-icon-files", name)
                self.assertEqual(path.name, name)
                return name, path.read_text(encoding="utf-8")

            name, text = store(head + '><path d="M0 0h9v9z"/></svg>')  # rengi yazılmamış
            self.assertTrue(name.endswith("-symbolic.svg"))
            self.assertIn('fill="#ffffff"', text)
            name, text = store(head + ' fill="none" stroke="currentColor"><path d="M0 0h9v9"/></svg>')
            self.assertFalse(name.endswith("-symbolic.svg"))  # çizgi simge doldurulmaz
            self.assertIn('fill="none"', text)
            self.assertIn('stroke="#ffffff"', text)
            name, text = store(head + '><path fill="#f00" d="M0 0h9v9z"/>'
                                      '<path style="fill:#00f" d="M0 0h2v9z"/></svg>')
            self.assertFalse(name.endswith("-symbolic.svg"))
            self.assertIn("#f00", text)
            self.assertIn("fill:#00f", text)
            for broken in ("merhaba", "<html/>", "<svg/>"):
                source.write_text(broken, encoding="utf-8")
                with self.assertRaises(ValueError):
                    menuicons.store(source)
            default = menuicons.builtin_path("atolye-mac-folder")
            for value in ("", "yok", "yok.svg", "../../simge.svg"):
                self.assertEqual(menuicons.find("menu-icon-files", value), default)

    def test_macos_preset_and_widget_photo(self):
        from gi.repository import GdkPixbuf
        # Bellekteki ayarlar bütün testlerde ortaktır; düzen sonraki testlere kalmasın.
        self.addCleanup(profiles.reset_all)
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": home, "XDG_CONFIG_HOME": home}):
            macos.apply_preset(1)
            panel = settings.get_settings(components.PANEL.schema)
            mac = settings.get_settings(components.MAC.schema)
            self.assertFalse(panel.get_boolean("atolye-merged"))
            self.assertTrue(panel.get_boolean("stockgs-keep-top-panel"))
            self.assertEqual(json.loads(panel.get_string("panel-lengths")), {"0": -1})
            self.assertEqual(json.loads(panel.get_string("panel-positions")), {"0": "BOTTOM"})
            self.assertEqual(panel.get_int("atolye-show-apps-index"), 0)
            self.assertTrue(panel.get_boolean("intellihide-hide-from-windows"))
            self.assertFalse(panel.get_boolean("intellihide-hide-from-monitor-windows"))
            self.assertEqual(panel.get_string("intellihide-behaviour"), "ALL_WINDOWS")
            self.assertEqual(mac.get_int("bar-height"), 28)
            self.assertEqual(mac.get_int("menu-start"), 12)
            self.assertTrue(mac.get_boolean("show-timex"))
            self.assertTrue(mac.get_boolean("show-widgets"))
            self.assertFalse(mac.get_boolean("widgets-locked"))
            self.assertEqual(mac.get_int("widget-calendar-size"), 158)
            self.assertEqual(mac.get_int("widget-clock-size"), 158)
            self.assertEqual(mac.get_int("widget-photo-width"), 330)
            self.assertEqual(mac.get_int("widget-photo-height"), 158)
            for coord in ("widget-calendar-x", "widget-calendar-y",
                          "widget-clock-x", "widget-clock-y",
                          "widget-photo-x", "widget-photo-y"):
                self.assertEqual(mac.get_int(coord), -1)
            self.assertEqual(mac.get_strv("bar-items")[-2:], ["right:shutdown", "right:clock"])
            self.assertIsNone(macos.find_widget_photo("../secret.png"))
            self.assertIsNone(macos.find_widget_photo(""))
            src = Path(home) / "photo.png"
            img = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 800, 600)
            img.fill(0x2288aaff)
            img.savev(str(src), "png", [], [])
            name = macos.store_widget_photo(src)
            saved = GdkPixbuf.Pixbuf.new_from_file(str(macos.find_widget_photo(name)))
            self.assertEqual((saved.get_width(), saved.get_height()), (660, 316))
            src.write_text("not an image")
            with self.assertRaises(ValueError):
                macos.store_widget_photo(src)

    def test_gestures(self):
        folder = self.root / components.GESTURES.uuid
        data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(data["uuid"], components.GESTURES.uuid)
        self.assertTrue((folder / "extension.js").is_file())

    def test_topbar(self):
        folder = self.root / components.TOPBAR.uuid
        data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((data["uuid"], data["settings-schema"]),
                         (components.TOPBAR.uuid, components.TOPBAR.schema))
        self.assertTrue(settings.has_key(components.TOPBAR.schema, "icon-spacing"))

    def test_terminal(self):
        folder = self.root / components.TERMINAL.uuid
        data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((data["uuid"], data["settings-schema"]),
                         (components.TERMINAL.uuid, components.TERMINAL.schema))
        self.assertNotIn("atolye-original", data)
        src = (folder / "extension.js").read_text(encoding="utf-8")
        self.assertIn("Shell.BlurEffect", src)
        self.assertIn("atolye-terminal-blur", src)
        term = settings.get_settings(components.TERMINAL.schema)
        self.assertEqual(term.get_default_value("opacity").unpack(), 80)
        self.assertEqual(term.get_default_value("unfocused-opacity").unpack(), 80)
        self.assertTrue(term.get_default_value("blur").unpack())
        self.assertEqual(term.get_default_value("blur-radius").unpack(), 0)
        self.assertAlmostEqual(term.get_default_value("blur-brightness").unpack(), 0.75)
        self.assertFalse(term.get_default_value("blur-only-focused").unpack())
        self.assertTrue(term.get_default_value("disable-in-fullscreen").unpack())

    def test_own_components(self):
        for component in components.OWN:
            folder = self.root / component.uuid
            data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual((data["uuid"], data["name"], data.get("atolye-original", "")),
                             (component.uuid, component.title, component.original))
            self.assertEqual((folder / "guard.js").is_file(), bool(component.original))

    def test_every_component_setting_exists(self):
        for page in catalog.COMPONENT_PAGES:
            for group in page.groups:
                for item in group.items:
                    self.assertTrue(settings.has_key(item.schema, item.key), item.id)


class Profiles(unittest.TestCase):
    def setUp(self):
        profiles.reset_all()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patch = mock.patch.dict(os.environ, XDG_DATA_HOME=folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.iface = settings.get_settings(catalog.IFACE)

    def test_restore_brings_back_values_and_defaults(self):
        self.iface.set_string("color-scheme", "prefer-dark")
        self.iface.set_double("text-scaling-factor", 1.25)
        path = profiles.backup()
        profiles.reset_all()
        self.iface.set_boolean("clock-show-seconds", True)
        applied, skipped = profiles.apply(profiles.load(path))
        self.assertEqual(skipped, [])
        self.assertGreater(applied, 0)
        self.assertEqual(self.iface.get_string("color-scheme"), "prefer-dark")
        self.assertEqual(self.iface.get_double("text-scaling-factor"), 1.25)
        self.assertFalse(self.iface.get_boolean("clock-show-seconds"))

    def test_bad_and_foreign_entries_are_skipped(self):
        bad = {
            f"{catalog.IFACE} color-scheme": "'mor'",
            f"{catalog.IFACE} clock-show-date": "bozuk",
            f"{catalog.IFACE} text-scaling-factor": "99.0",
            "org.gnome.desktop.lockdown disable-command-line": "true",
        }
        applied, skipped = profiles.apply(bad)
        self.assertEqual((applied, sorted(skipped)), (0, sorted(bad)))

    def test_invalid_files(self):
        path = self.root / "x.json"
        for text in ("{", "[]", '{"app": "baska", "settings": {}}',
                     '{"app": "atolye", "format": 99, "settings": {}}'):
            path.write_text(text)
            with self.assertRaises(ValueError):
                profiles.load(path)

    def test_backups_in_same_second_do_not_overwrite(self):
        with mock.patch("time.strftime", return_value="2026-01-01_00-00-00"):
            self.assertNotEqual(profiles.backup(), profiles.backup())
        self.assertEqual(len(profiles.backups()), 2)


class Maintenance(unittest.TestCase):
    def test_simulation(self):
        text = "Reading...\nInst a [1] (2 Debian:13 [amd64])\nConf a (2)\nRemv b [1]\nPurg c [1]\n"
        self.assertEqual(maintenance.parse_simulation(text), (["a"], ["b", "c"]))

    def test_policy(self):
        text = ("a:\n  Installed: 1.0\n  Candidate: 1.1\n  Version table:\n     1.1 500\n"
                "b:\n  Installed: (none)\n  Candidate: 2\n"
                "c:\n  Installed: (none)\n  Candidate: (none)\n")
        self.assertEqual(maintenance.parse_policy(text),
                         {"a": "installed", "b": "available", "c": "missing"})

    def test_only_listed_packages(self):
        self.assertEqual(maintenance.install_argv("flatpak")[-1], "flatpak")
        with self.assertRaises(ValueError):
            maintenance.install_argv("--allow-unauthenticated")

    def test_thumbnails(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.dict(os.environ, XDG_CACHE_HOME=root):
            self.assertEqual(maintenance.clear_thumbnails(), 0)
            big = Path(root, "thumbnails", "large")
            big.mkdir(parents=True)
            (big / "a.png").write_bytes(b"x" * 100)
            Path(root, "keep").write_text("k")
            self.assertEqual(maintenance.clear_thumbnails(), 100)
            self.assertTrue(Path(root, "keep").exists())


class Scaffold(unittest.TestCase):
    def test_create(self):
        with tempfile.TemporaryDirectory() as root:
            for template, _ in scaffold.TEMPLATES:
                path = scaffold.create("Dene “me”", f"{template}@ornek", "", template, 48, root)
                data = json.loads((path / "metadata.json").read_text())
                self.assertEqual(data["uuid"], path.name)
                self.assertEqual(data["shell-version"], ["48"])
            with self.assertRaises(ValueError):
                scaffold.create("x", "plain@ornek", "", "plain", 48, root)

    def test_rejects_paths(self):
        for uuid in ("", "ad", "../x@y", "a/b@c", "a@", "@b", ".a@b", "a@b\n"):
            self.assertFalse(scaffold.valid_uuid(uuid), uuid)


class Misc(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(shell.parse_major("GNOME Shell 48.4"), 48)
        self.assertIsNone(shell.parse_major(""))
        self.assertIn("--nested", shell.nested_argv(48))
        self.assertIn("--devkit", shell.nested_argv(49))

    def test_themes(self):
        with tempfile.TemporaryDirectory() as root:
            for sub in ("icons/A/cursors", "icons/B", "themes/T/gtk-3.0", "themes/Yok"):
                Path(root, sub).mkdir(parents=True)
            Path(root, "icons/B/index.theme").write_text("[Icon Theme]\nDirectories=16x16\n")
            Path(root, "icons/A/index.theme").write_text("[Icon Theme]\nName=A\n")
            self.assertIn("A", themes.find("cursors", [root]))
            self.assertNotIn("A", themes.find("icons", [root]))
            self.assertIn("B", themes.find("icons", [root]))
            self.assertIn("T", themes.find("gtk", [root]))
            self.assertNotIn("Yok", themes.find("gtk", [root]))


if __name__ == "__main__":
    unittest.main()
