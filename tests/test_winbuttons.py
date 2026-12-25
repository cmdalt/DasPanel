"""Pencere düğmesi testleri. Geçici bir ev klasöründe çalışır."""

import os
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from atolye import glyphs, winbuttons
from tests.test_cursor import FakeSettings


class WindowButtons(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.gtk4 = self.home / "config/gtk-4.0"
        self.overrides = self.home / "share/flatpak/overrides/global"
        env = {"HOME": folder.name, "XDG_DATA_HOME": str(self.home / "share"),
               "XDG_CONFIG_HOME": str(self.home / "config")}
        for patch in (mock.patch.dict(os.environ, env),
                      mock.patch.object(winbuttons, "has_flatpak", lambda: True)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("FLATPAK_USER_DIR", None)
        self.gsettings = FakeSettings(button_layout="appmenu:close")

    def test_apply_twice_and_restore(self):
        design = winbuttons.Design()
        winbuttons.apply(design, self.gsettings)
        winbuttons.apply(replace(design, size=20), self.gsettings)
        self.assertEqual(self.gsettings.values["button-layout"], "close,minimize,maximize:appmenu")
        self.assertEqual((self.gtk4 / "gtk.css").read_text().count("@import"), 1)
        self.assertIn("min-width: 20px", (self.gtk4 / winbuttons.CSS).read_text())
        self.assertIn("titlebutton",
                      (self.home / "config/gtk-3.0" / winbuttons.CSS).read_text())
        self.assertEqual(winbuttons.load(), replace(design, size=20))
        winbuttons.restore(self.gsettings)
        self.assertFalse(winbuttons.installed())
        self.assertEqual(list(self.gtk4.iterdir()), [])
        self.assertEqual(self.gsettings.values["button-layout"], "appmenu:close")

    def test_user_css_is_kept(self):
        self.gtk4.mkdir(parents=True)
        main = self.gtk4 / "gtk.css"
        for text in ("window { color: red; }", "a {}\n\nb {}\n"):
            main.write_text(text)
            winbuttons.apply(winbuttons.Design(), self.gsettings)
            self.assertTrue(main.read_text().startswith(text))
            winbuttons.restore(self.gsettings)
            self.assertEqual(main.read_text().rstrip("\n"), text.rstrip("\n"))

    def test_linked_css_is_kept(self):
        theme = self.home / "tema/gtk.css"
        theme.parent.mkdir()
        theme.write_text("tema {}\n")
        self.gtk4.mkdir(parents=True)
        main = self.gtk4 / "gtk.css"
        main.symlink_to("../../tema/gtk.css")
        winbuttons.apply(winbuttons.Design(), self.gsettings)
        self.assertFalse(main.is_symlink())
        self.assertIn(theme.name, main.read_text())
        self.assertEqual(theme.read_text(), "tema {}\n")
        winbuttons.restore(self.gsettings)
        self.assertEqual(os.readlink(main), "../../tema/gtk.css")

    def test_flatpak_permission(self):
        self.overrides.parent.mkdir(parents=True)
        before = "[Context]\nfilesystems=home;xdg-config/gtk-3.0;\n\n[Environment]\nA=1\n"
        self.overrides.write_text(before)
        design = winbuttons.Design()
        winbuttons.apply(design, self.gsettings)
        winbuttons.apply(design, self.gsettings)
        self.assertIn("filesystems=home;xdg-config/gtk-3.0;xdg-config/gtk-4.0:ro;",
                      self.overrides.read_text())
        winbuttons.apply(replace(design, flatpak=False), self.gsettings)
        self.assertEqual(self.overrides.read_text(), before)
        winbuttons.apply(design, self.gsettings)
        winbuttons.restore(self.gsettings)
        self.assertEqual(self.overrides.read_text(), before)

    def test_icons_visible_by_default(self):
        self.assertEqual({design.icons for _, design in winbuttons.PRESETS}, {"always"})
        for version in (3, 4):
            self.assertNotIn("background-image: none; box-shadow",
                             winbuttons.css(winbuttons.Design(), version))
        winbuttons.write(winbuttons.Design(icons="hover"), winbuttons.STORE)
        self.assertEqual(winbuttons.load().icons, "hover")  # kayıtlı seçim korunur

    def test_icon_shapes(self):
        """Kendi şekillerimiz simge temasının rengini gizler; tema seçilirse resim yazılmaz."""
        for version in (3, 4):
            own = winbuttons.css(winbuttons.Design(), version)
            theme = winbuttons.css(winbuttons.Design(glyphs="theme"), version)
            self.assertIn(".maximized ", own)
            self.assertIn("url(", own)
            self.assertNotIn("url(", theme)
            self.assertNotIn("color: transparent", theme)

    def test_glyphs_stay_inside(self):
        for name in glyphs.NAMES:
            for px, zoom in ((10, 1.0), (14, 1.0), (32, 1.0), (20, winbuttons.PLAIN_ZOOM)):
                for shape in glyphs.shapes(name, px, zoom):
                    for value in (part for point in shape for part in point):
                        self.assertTrue(0 <= value <= px, (name, px, value))

    def test_glyph_parts_turn_the_same_way(self):
        for name in glyphs.NAMES:
            areas = [sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(shape, shape[1:] + shape[:1]))
                     for shape in glyphs.shapes(name, 14)]
            self.assertTrue(all(area * areas[0] > 0 for area in areas), name)

    def test_gtk3_images(self):
        winbuttons.apply(winbuttons.Design(), self.gsettings)
        folder = self.home / "config/gtk-3.0"
        used = set(re.findall(r'url\("([^"]+)"\)', (folder / winbuttons.CSS).read_text()))
        self.assertTrue(used)
        self.assertEqual({str(path.relative_to(folder)) for path in
                          (folder / winbuttons.IMAGES).iterdir()}, used)
        self.assertFalse((self.gtk4 / winbuttons.IMAGES).exists())
        winbuttons.restore(self.gsettings)
        self.assertFalse((folder / winbuttons.IMAGES).exists())

    def test_css_covers_every_design(self):
        for shape, _ in winbuttons.SHAPES:
            for icons, _ in winbuttons.ICONS:
                for version in (3, 4):
                    text = winbuttons.css(winbuttons.Design(shape=shape, icons=icons), version)
                    self.assertEqual(text.count("{"), text.count("}"))
                    for name in winbuttons.NAMES:
                        self.assertIn(f".{name}", text)


if __name__ == "__main__":
    unittest.main()
