"""Açılış ekranı testleri. Gerçek sistem dosyalarına ve komutlara dokunmaz."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version("GdkPixbuf", "2.0")

from atolye import boot, bootanim  # noqa: E402
from atolye.design import data_home  # noqa: E402

CONFIG = "# eski grub.cfg\n"


class FakeSystem(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "root")
        for name, text in {
            "etc/default/grub": "GRUB_TIMEOUT=5\n", boot.GRUB_CFG: CONFIG,
            boot.GRUB_ENV: "x", "boot/initrd.img-6": "x",
            "etc/plymouth/plymouthd.conf": "[Daemon]\nTheme=ceratopsian\n",
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        (self.root / "etc/grub.d").mkdir()
        (self.root / "usr/share/plymouth/themes/ceratopsian").mkdir(parents=True)
        self.calls, self.fail = [], None
        for target, value in (("ROOT", self.root), ("_run", self.run_command)):
            patch = mock.patch.object(boot, target, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(boot.shutil, "which", return_value="/bin/true")
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, XDG_CACHE_HOME=folder.name, XDG_DATA_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)

    def run_command(self, *argv):
        self.calls.append(argv)
        if argv[0] == self.fail:
            raise boot.BootError("bozuk")
        if argv[0] == "grub-mkconfig":
            (self.root / boot.GRUB_CFG).write_text("yeni")
        if argv[0] == "plymouth-set-default-theme":
            text = "" if argv[1] == "--reset" else f"Theme={argv[1]}\n"
            (self.root / boot.PLYMOUTH_CONF).write_text("[Daemon]\n" + text)

    def exists(self, name):
        return (self.root / name).exists()


class Grub(FakeSystem):
    def test_hide_and_show(self):
        boot.hide_grub(1)
        self.assertTrue(boot.grub_hidden())
        self.assertTrue(os.access(self.root / boot.GRUB_SCRIPT, os.X_OK))
        self.assertTrue(self.exists(boot.GRUB_DEFAULTS))
        boot.show_grub()
        self.assertFalse(self.exists(boot.GRUB_SCRIPT))
        self.assertFalse(self.exists(boot.GRUB_DEFAULTS))
        self.assertEqual((self.root / "etc/default/grub").read_text(), "GRUB_TIMEOUT=5\n")

    def test_failure_restores_everything(self):
        for command in ("grub-mkconfig", "grub-script-check"):
            self.fail = command
            with self.assertRaises(boot.BootError):
                boot.hide_grub(0)
            self.assertFalse(self.exists(boot.GRUB_SCRIPT))
            self.assertFalse(self.exists(boot.GRUB_DEFAULTS))
            self.assertEqual((self.root / boot.GRUB_CFG).read_text(), CONFIG)

    def test_wait_is_limited(self):
        with self.assertRaises(boot.BootError):
            boot.hide_grub(99)

    def test_defaults_add_each_word_once(self):
        script = boot.DEFAULTS_TEXT + 'echo "$GRUB_CMDLINE_LINUX_DEFAULT"'
        for before, after in (("quiet", "quiet splash vt.global_cursor_default=0"),
                              ("nomodeset splash", "nomodeset splash quiet vt.global_cursor_default=0")):
            done = subprocess.run(["sh", "-c", script], text=True, capture_output=True,
                                  env={"GRUB_CMDLINE_LINUX_DEFAULT": before})
            self.assertEqual(done.stdout.strip(), after)

    def script_output(self, fs, abstraction, wait):
        with tempfile.TemporaryDirectory() as tools:
            probe = Path(tools, "grub-probe")
            probe.write_text("#!/bin/sh\ncase $1 in *=fs) echo %s;; *) echo %s;; esac\n"
                             % (fs, abstraction))
            probe.chmod(0o755)
            return subprocess.run(["sh", "-c", boot.grub_script(wait)], text=True, check=True,
                                  capture_output=True, env={"PATH": tools + ":/usr/bin:/bin"}).stdout

    def test_environment_is_written_only_where_possible(self):
        self.assertIn("save_env atolye_boot", self.script_output("ext2", "", 0))
        self.assertNotIn("sleep", self.script_output("ext2", "", 0))
        for fs, abstraction in (("btrfs", ""), ("ext2", "lvm"), ("", "")):
            text = self.script_output(fs, abstraction, 0)
            self.assertNotIn("save_env", text)
            self.assertIn("sleep --interruptible 1", text)

    @unittest.skipUnless(shutil.which("grub-script-check"), "grub-common yok")
    def test_output_is_valid_grub_script(self):
        for args in (("ext2", "", 0), ("ext2", "", 2), ("btrfs", "", 0)):
            subprocess.run(["grub-script-check"], input=self.script_output(*args), text=True,
                           check=True)


class Theme(FakeSystem):
    def export(self, **changes):
        return str(bootanim.export(bootanim.Design(**changes)))

    def test_install_and_remove(self):
        boot.install_theme(self.export())
        self.assertTrue(boot.theme_installed())
        folder = self.root / boot.THEME_DIR
        self.assertIn("frame_count = 40;", (folder / "atolye.script").read_text())
        self.assertTrue((folder / "frame-39.png").exists())
        boot.install_theme(self.export(style="ring"))  # ikinci kez: ilk tema unutulmaz
        boot.remove_theme()
        self.assertEqual(boot.configured_theme(), "ceratopsian")
        self.assertFalse(folder.exists())
        self.assertFalse(self.exists(boot.GRUB_DEFAULTS))

    def test_removing_theme_keeps_grub_hidden(self):
        boot.hide_grub(1)
        boot.install_theme(self.export())
        boot.remove_theme()
        self.assertTrue(boot.grub_hidden())
        self.assertTrue(self.exists(boot.GRUB_DEFAULTS))

    def test_failure_restores_theme(self):
        self.fail = "update-initramfs"
        with self.assertRaises(boot.BootError):
            boot.install_theme(self.export())
        self.assertEqual(boot.configured_theme(), "ceratopsian")
        self.assertFalse(self.exists(boot.THEME_DIR))

    def test_no_space(self):
        with mock.patch.object(boot.shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            with self.assertRaises(boot.BootError):
                boot.install_theme(self.export())
        self.assertEqual(self.calls, [])

    def test_untrusted_input(self):
        def info(folder, **changes):
            path = Path(folder, "theme.json")
            path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))

        def link(folder):
            Path(folder, "frame-0.png").unlink()
            Path(folder, "frame-0.png").symlink_to("/etc/passwd")

        for spoil in (link,
                      lambda f: Path(f, "frame-1.png").write_text("PNG değil"),
                      lambda f: Path(f, "bullet.png").unlink(),
                      lambda f: info(f, frames=100000),
                      lambda f: info(f, ticks="2); kötü("),
                      lambda f: info(f, background=[0, 0]),
                      lambda f: info(f, background=["x", 0, 0]),
                      lambda f: Path(f, "theme.json").write_text("[]")):
            folder = self.export()
            spoil(folder)
            with self.assertRaises(boot.BootError):
                boot.load_design(folder)


class Drawing(FakeSystem):
    def gif(self, *args):
        path = Path(os.environ["XDG_CACHE_HOME"], "a.gif")
        subprocess.run(["convert", *args, str(path)], check=True)
        return str(path)

    def test_every_style(self):
        for style, _ in bootanim.STYLES:
            if style != "gif":
                frames = bootanim.render(bootanim.Design(style=style, seconds=1.0))
                self.assertEqual(len(frames), 25)
                self.assertNotEqual(bytes(frames[0].get_data()), bytes(frames[8].get_data()))

    def test_long_loops_stay_within_limit(self):
        frames = bootanim.render(bootanim.Design(seconds=60))
        self.assertLessEqual(len(frames), boot.MAX_FRAMES)

    @unittest.skipUnless(shutil.which("convert"), "ImageMagick yok")
    def test_gif_keeps_timing_and_ratio(self):
        path = self.gif("-delay", "20", "-size", "80x40", "xc:red", "xc:blue", "xc:lime",
                        "-loop", "0")
        frames = bootanim.render(bootanim.Design(style="gif", gif=path, size=100))
        self.assertEqual((frames[0].get_width(), frames[0].get_height()), (200, 100))
        self.assertAlmostEqual(len(frames), 15, delta=1)  # 3 x 200 ms, 25 kare/sn

    def test_bad_files(self):
        path = Path(os.environ["XDG_CACHE_HOME"], "bozuk")
        path.write_text("resim değil")
        for design in (bootanim.Design(style="gif"), bootanim.Design(style="gif", gif=str(path))):
            with self.assertRaises(bootanim.DesignError):
                bootanim.render(design)
        with self.assertRaises(bootanim.DesignError):
            bootanim.load_logo(bootanim.Design(logo=str(path)))

    def test_saved_design_survives_damage(self):
        design = bootanim.Design(style="ring", color=(1.0, 0.5, 0.0))
        bootanim.save(design)
        self.assertEqual(bootanim.load(), design)
        (data_home() / "atolye" / bootanim.STORE).write_text(
            '{"style": "yok", "color": [1], "size": "x"}')
        self.assertEqual(bootanim.load(), bootanim.Design())


if __name__ == "__main__":
    unittest.main()
