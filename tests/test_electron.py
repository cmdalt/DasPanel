"""Electron düğmeleri testleri. Geçici klasörlerde sahte uygulamalarla çalışır."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atolye import electron, winbuttons

DESKTOP = """[Desktop Entry]
Name=Deneme
Exec={exec} --a "b c" %U
DBusActivatable=true
[Desktop Action yeni]
Name=Yeni
Exec={exec} --yeni
"""


class Electron(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="atolye deneme ")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.system = self.home / "sistem"
        self.system.mkdir()
        env = {"HOME": folder.name, "XDG_DATA_HOME": str(self.home / "share"),
               "XDG_CONFIG_HOME": str(self.home / "config"), "XDG_DATA_DIRS": str(self.home / "usr")}
        for patch in (mock.patch.dict(os.environ, env),
                      mock.patch.object(electron, "SYSTEM", (self.system,)),
                      mock.patch.object(electron, "_packaged", dict)):
            patch.start()
            self.addCleanup(patch.stop)
        theme = self.home / "usr/icons/Papirus"
        theme.mkdir(parents=True)
        (theme / "index.theme").write_text(
            "[Icon Theme]\nName=Papirus\nDirectories=16x16/a\n[16x16/a]\nSize=16\n")

    def app(self, name, version):
        folder = self.home / "opt" / name
        (folder / "resources").mkdir(parents=True)
        (folder / "resources/app.asar").touch()
        (folder / "chrome_100_percent.pak").touch()
        program = folder / name
        program.write_text(f"#!/bin/sh\n# Electron/{version}\n"
                           'printf "%s|" "$XDG_DATA_DIRS" "$@"\n')
        program.chmod(0o755)
        return program

    def desktop(self, name, program, folder=None):
        folder = folder or self.system
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / f"{name}.desktop"
        file.write_text(DESKTOP.format(exec=f'"{program}"'))
        return file

    def test_find_apps(self):
        self.desktop("yeni", self.app("yeni", "45.8.2"))
        self.desktop("eski", self.app("eski", "39.1.0"))
        self.desktop("baska", "/bin/sh")
        link = self.home / "bin"
        link.symlink_to(self.home / "opt/yeni/yeni")
        self.desktop("kisayol", link)
        found = {app.file.stem: (app.version, app.supported) for app in electron.find_apps()}
        self.assertEqual(found, {"yeni": (45, True), "eski": (39, False), "kisayol": (45, True)})

    def test_apply_and_restore(self):
        program = self.app("yeni", "45.8.2")
        self.desktop("yeni", program)
        self.desktop("eski", self.app("eski", "39.1.0"))
        own = self.desktop("kendi", program, electron.user_folder())
        auto = self.desktop("oto", program, self.home / "config/autostart")
        before = own.read_text()
        copy = electron.user_folder() / "yeni.desktop"
        for _ in range(2):
            apps = winbuttons.apply_electron(winbuttons.Design())
            self.assertEqual([app.file.stem for app in apps], ["kendi", "yeni"])
            self.assertFalse((electron.user_folder() / "eski.desktop").exists())
            for file in (copy, own, auto):
                self.assertEqual(file.read_text().count("electron-baslat"), 2, file)
            self.assertIn("DBusActivatable=false", copy.read_text())
            self.assertIn(f"TryExec={program}", copy.read_text())
        # Başlatıcı komutu ve değişkenleri bozmadan iletmeli.
        done = subprocess.run([electron.launcher(), program, "b c"], capture_output=True, text=True)
        dirs, argument, _ = done.stdout.split("|")
        self.assertEqual(argument, "b c")
        self.assertEqual(dirs.split(":")[1], str(self.home / "usr"))
        theme = Path(dirs.split(":")[0], "icons/Papirus")
        self.assertIn("Directories=atolye,atolye@2x,16x16/a", (theme / "index.theme").read_text())
        self.assertIn("#ff5f57", (theme / "atolye/window-close-symbolic.svg").read_text())
        electron.restore()
        self.assertFalse(copy.exists())
        self.assertEqual((own.read_text(), auto.read_text()), (before, before))

    def test_svg_for_every_design(self):
        from xml.dom.minidom import parseString
        for shape, _ in winbuttons.SHAPES:
            for icons, _ in winbuttons.ICONS:
                for cover in (True, False):
                    design = winbuttons.Design(shape=shape, icons=icons)
                    for name in electron.glyphs.PATHS:
                        text = electron._svg(name, design, "#ff0000", "#800000", "#000000", cover)
                        shapes = parseString(text).documentElement.childNodes.length
                        self.assertGreaterEqual(shapes, 1)


if __name__ == "__main__":
    unittest.main()
