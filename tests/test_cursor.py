"""İmleç teması testleri. Geçici bir ev klasöründe çalışır."""

import os
import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from atolye import cursor, gemset, themes


def parse(path):
    """Xcursor dosyasındaki (anma, en, boy, x, y, süre, noktalar) kayıtları."""
    data = path.read_bytes()
    magic, header, _version, count = struct.unpack("<4sIII", data[:16])
    assert (magic, header) == (b"Xcur", 16)
    images = []
    for index in range(count):
        kind, nominal, offset = struct.unpack("<III", data[16 + 12 * index:28 + 12 * index])
        chunk = struct.unpack("<9I", data[offset:offset + 36])
        assert chunk[:4] == (36, kind, nominal, 1) and kind == 0xFFFD0002
        width, height, x, y, delay = chunk[4:]
        pixels = data[offset + 36:offset + 36 + width * height * 4]
        assert len(pixels) == width * height * 4
        images.append((nominal, width, height, x, y, delay, pixels))
    return images


class FakeSettings:
    """Gio.Settings yerine geçen küçük sözlük."""

    def __init__(self, **values):
        self.values = {key.replace("_", "-"): value for key, value in values.items()}

    def get_string(self, key):
        return self.values.get(key, "Adwaita")

    def get_user_value(self, key):
        value = self.values.get(key)
        return None if value is None else mock.Mock(unpack=lambda: value)

    def set_string(self, key, value):
        self.values[key] = value

    set_int = set_string

    def reset(self, key):
        self.values.pop(key, None)


class CursorTheme(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        patch = mock.patch.dict(os.environ, HOME=folder.name,
                                XDG_DATA_HOME=str(self.home / "share"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_exported_theme(self):
        design = cursor.Design(size=40)
        old = self.home / ".icons" / cursor.THEMES[0]
        old.parent.mkdir()
        old.symlink_to(self.home)  # eski bir bağlantı yenilenmeli
        target = cursor.export(design, cursor.THEMES[0])
        for name in cursor.NAMES:
            images = parse(target / "cursors" / name)
            self.assertLessEqual({24, 32, 40, 48, 60, 64, 80}, {i[0] for i in images}, name)
            for nominal, width, height, x, y, delay, pixels in images:
                self.assertEqual((width, height), (nominal, nominal))
                self.assertTrue(x < width and y < height)
                self.assertTrue(any(pixels))
                self.assertEqual(bool(delay), name in ("wait", "progress"))
        for link in (target / "cursors").iterdir():
            self.assertTrue(link.exists(), link)
        self.assertTrue((target / "cursors/left_ptr").is_symlink())
        self.assertTrue((self.home / ".icons" / cursor.THEMES[0] / "cursors/default").is_file())
        self.assertIn(cursor.THEMES[0], themes.find("cursors"))
        self.assertNotIn(cursor.THEMES[0], themes.find("icons"))
        # Aynı ada yeniden yazma eskisini tamamen değiştirir, artık bırakmaz.
        before = (target / "cursors/default").read_bytes()
        cursor.export(replace(design, color=(1.0, 0.0, 0.0)), cursor.THEMES[0])
        self.assertNotEqual((target / "cursors/default").read_bytes(), before)
        self.assertEqual([p.name for p in target.parent.iterdir()], [cursor.THEMES[0]])

    def test_foreign_folder_is_kept(self):
        folder = self.home / "share/icons" / cursor.THEMES[0]
        folder.mkdir(parents=True)
        (folder / "x").write_text("x")
        with self.assertRaises(cursor.CursorError):
            cursor.export(cursor.Design(), cursor.THEMES[0])
        self.assertTrue((folder / "x").exists())

    def test_hotspot_is_on_the_tip(self):
        # Tıklama noktası imlecin üstünde ya da hemen yanında olmalı, şekil taşmamalı.
        for shape, _label in cursor.SHAPES:
            for roundness in (0, 100):
                for width in (0.0, 3.0):
                    design = cursor.Design(shape=shape, roundness=roundness, outline_width=width,
                                           shadow=False)
                    surface, (x, y) = cursor.draw(design, "default", 64)
                    data, stride = bytes(surface.get_data()), surface.get_stride()

                    def alpha(px, py):
                        return data[py * stride + px * 4 + 3]
                    near = max(alpha(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                    self.assertGreater(near, 100, (shape, roundness, width))
                    edge = [alpha(i, j) for i in range(64) for j in (0, 63)]
                    edge += [alpha(j, i) for i in range(64) for j in (0, 63)]
                    self.assertLess(max(edge), 100, (shape, roundness, width))

    def test_design_changes_pixels(self):
        base = cursor.Design()
        images = {bytes(cursor.draw(d, "default", 32)[0].get_data()) for d in (
            base, replace(base, color=(0.0, 0.0, 0.0)), replace(base, outline_width=1.0),
            replace(base, relief=False), replace(base, shadow=False), replace(base, roundness=0),
            *(replace(base, shape=shape) for shape, _ in cursor.SHAPES[1:]))}
        self.assertEqual(len(images), 13)

    def test_gem_set(self):
        design = cursor.Design(shape="gem", size=32, **gemset.LOOK)
        target = cursor.export(design, cursor.THEMES[0]) / "cursors"
        plain = cursor.files(cursor.Design())
        gem = cursor.files(design)
        names = [name for entry in gem.items() for name in (entry[0], *entry[1])]
        self.assertEqual(len(names), len(set(names)))
        # Diğer şekillerde olan her ad sette de bulunmalı.
        self.assertLessEqual({n for e in plain.items() for n in (e[0], *e[1])}, set(names))
        for name in names:
            self.assertTrue((target / name).is_file(), name)
        for side in ("n", "s", "e", "w", "ne", "nw", "se", "sw"):
            self.assertFalse((target / f"{side}-resize").is_symlink())
        self.assertEqual(len({(target / name).read_bytes() for name in gem}), len(gem))
        for name in gem:
            surface, _spot = cursor.draw(design, name, 64)
            data, stride = bytes(surface.get_data()), surface.get_stride()
            edge = [data[y * stride + x * 4 + 3] for i in range(64)
                    for x, y in ((0, i), (63, i), (i, 0), (i, 63))]
            self.assertLess(max(edge), 100, name)

    def test_saved_design_survives_damage(self):
        design = cursor.Design(shape="drop", color=(1.0, 0.5, 0.0), relief=False, size=72)
        cursor.save(design)
        self.assertEqual(cursor.load(), design)
        (self.home / "share/atolye" / cursor.STORE).write_text(
            '{"shape": "yok", "relief": 3, "size": 9000, "color": "x"}')
        self.assertEqual(cursor.load(), cursor.Design(size=cursor.MAX_SIZE))

    def test_activate_and_restore(self):
        for start in ({"cursor_theme": "Bibata", "cursor_size": 48}, {}):
            gsettings = FakeSettings(**start)
            before = dict(gsettings.values)
            for expected in (*cursor.THEMES, cursor.THEMES[0]):
                theme = cursor.next_theme(gsettings)
                self.assertEqual(theme, expected)
                cursor.activate(gsettings, theme, 64)
            self.assertEqual(gsettings.values["cursor-size"], 64)
            cursor.restore(gsettings)
            self.assertEqual(gsettings.values, before)


if __name__ == "__main__":
    unittest.main()
