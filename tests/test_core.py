"""Ekran gerektirmeyen testler. Çalıştırma: GSETTINGS_BACKEND=memory python3 -m unittest"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

os.environ["GSETTINGS_BACKEND"] = "memory"

from atolye import catalog, components, effects, maintenance, profiles, scaffold, settings, shell, themes  # noqa: E402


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
        blur = components.BLUR
        ours, old = blur.uuid, blur.original
        self.assertFalse(components.status(blur, {}).available)
        # Ayrı eklenti çalışırken bileşen açık olarak işaretli olsa da çalışmaz.
        both = {ours: self.info(1, enabled=True), old: self.info(1, 2, True)}
        self.assertEqual((components.status(blur, both).on, components.status(blur, both).separate),
                         (False, True))
        taken = {ours: self.info(1, enabled=True), old: self.info(2, 2)}
        status = components.status(blur, taken)
        self.assertTrue(status.on and status.removable and not status.separate)
        packaged = {ours: self.info(1), old: self.info(2, 1)}
        self.assertFalse(components.status(blur, packaged).removable)
        # Bu GNOME sürümünde çalışmayan ayrı eklenti engel değildir.
        stale = {ours: self.info(1), old: self.info(4, 2, True)}
        self.assertTrue(components.status(blur, stale).on)
        self.assertFalse(components.status(blur, taken, True).available)

    def test_monitors(self):
        self.assertEqual(components.read_monitors("{}", 48), 48)
        self.assertEqual(components.read_monitors("bozuk", 48), 48)
        self.assertEqual(components.read_monitors('{"DEL-1": 40, "1": 60}', 48), 40)
        self.assertEqual(json.loads(components.write_monitors('{"DEL-1": 40}', 52, 2)),
                         {"DEL-1": 52, "0": 52, "1": 52})

    def test_full_order(self):
        self.assertEqual(components.full_order(["b", "x", "b"], ["a", "b", "c"]), ["b", "a", "c"])

    def test_app_gap(self):
        self.assertEqual(components.app_gap(8, 4), 32)
        for gap in range(16, 82, 2):
            self.assertEqual(components.app_gap(components.app_margin(gap, 4), 4), gap)
        self.assertEqual(components.app_margin(8, 4), 0)

    def test_effects(self):
        before = GLib.Variant.parse(GLib.VariantType("a{sa{sv}}"), '''{
            'a': {'name': <'A'>, 'effects': <[
                <{'type': <'dual_kawase_blur'>, 'id': <'1'>, 'params': <{'unscaled_radius': <12>}>}>,
                <{'type': <'color'>, 'id': <'2'>, 'params': <{'color': <(1.0, 1.0, 1.0, 0.5)>}>}>
            ]>}, 'pipeline_default': {'name': <'V'>, 'effects': <[
                <{'type': <'dual_kawase_blur'>, 'id': <'3'>, 'params': <{'brightness': <0.6>}>}>]>}}''',
            None, None)
        self.assertEqual(effects.read(before, "brightness", 1), 0.6)
        self.assertEqual(effects.read(before, "unscaled_radius", 30), 12)
        after = effects.write(before, "unscaled_radius", 50.0)
        expected = before.unpack()
        expected["a"]["effects"][0]["params"]["unscaled_radius"] = 50
        expected["pipeline_default"]["effects"][0]["params"]["unscaled_radius"] = 50
        self.assertEqual(after.unpack(), expected)
        self.assertEqual(after.print_(True).count("<50>"), 2)
        self.assertEqual(effects.write(after, "unscaled_radius", 12).get_type_string(), "a{sa{sv}}")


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

    def test_single_panel_is_the_default(self):
        panel = settings.get_settings(components.PANEL.schema)
        self.assertTrue(panel.get_default_value("atolye-merged").unpack())
        self.assertTrue(panel.get_default_value("stockgs-keep-top-panel").unpack())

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
