"""Ekran gerektirmeyen testler. Çalıştırma: GSETTINGS_BACKEND=memory python3 -m unittest"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["GSETTINGS_BACKEND"] = "memory"

from atolye import catalog, maintenance, profiles, scaffold, settings, shell, themes  # noqa: E402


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
        # xkb-options tek anahtardır; birkaç satır onun farklı seçeneklerini yönetir.
        ids = [item.id for item in catalog.all_items() if item.key != "xkb-options"]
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
