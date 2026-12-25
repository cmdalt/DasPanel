"""Pencere düğmelerinin görünümünü GTK 3 ve GTK 4 kullanıcı stiline yazar.

Kendi kurallarımız ayrı bir dosyadadır; kullanıcının gtk.css dosyasına tek satır eklenir.
"""

import colorsys
import json
import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from gi.repository import GLib

from . import electron, glyphs, settings
from .design import data_home, read, write

NAMES = ("close", "minimize", "maximize")
SHAPES = (
    ("circle", "Daire"),
    ("rounded", "Yuvarlak köşeli kare"),
    ("square", "Kare"),
    ("pill", "Hap"),
    ("plain", "Yalnızca simge"),
)
ICONS = (
    ("hover", "Fare üzerindeyken"),
    ("always", "Her zaman"),
    ("never", "Hiçbir zaman"),
)
GLYPHS = (
    ("own", "Atölye"),
    ("theme", "Simge temasından"),
)
ELECTRON = (
    ("cover", "Büyük ve renkli"),
    ("same", "Seçilen boyutta, gri halkalı"),
    ("off", "Değiştirme"),
)
TOOLKITS = {"gtk-3.0": 3, "gtk-4.0": 4}
STORE = "dugmeler.json"
PREVIOUS = "dugmeler-onceki.json"
CSS = "atolye-dugmeler.css"
IMAGES = "atolye-dugmeler"  # GTK 3 simgelerinin klasörü
IMPORT = f'@import url("{CSS}"); /* Atölye pencere düğmeleri */'
PLAIN_ZOOM = 1.6  # çevresinde düğme olmayan simge kareyi doldurur
LINKED = "/* Atölye: bağlantı "  # gtk.css önceden sembolik bağlantıysa hedefi burada durur
FLATPAK = tuple(f"xdg-config/{folder}:ro" for folder in TOOLKITS)


@dataclass
class Design:
    shape: str = "circle"
    size: int = 14  # piksel
    gap: int = 8
    close: tuple = (1.0, 0.373, 0.341)
    minimize: tuple = (1.0, 0.741, 0.231)
    maximize: tuple = (0.184, 0.788, 0.271)
    icons: str = "always"
    glyphs: str = "own"
    border: bool = True
    inactive: bool = True  # arka plandaki pencerelerde gri
    left: bool = True
    show_minimize: bool = True
    show_maximize: bool = True
    flatpak: bool = True
    electron: str = "cover"


_GRAY, _RED = (0.45, 0.45, 0.48), (0.88, 0.11, 0.14)
PRESETS = (
    ("Mac", Design()),
    ("Pastel", Design(shape="rounded", size=18, gap=6, close=(0.95, 0.55, 0.66),
                      minimize=(0.98, 0.83, 0.6), maximize=(0.6, 0.85, 0.65), icons="always",
                      border=False, left=False)),
    ("Hap", Design(shape="pill", size=12, gap=6, close=(0.93, 0.36, 0.36),
                   minimize=(0.36, 0.6, 0.95), maximize=(0.36, 0.78, 0.6), left=False)),
    ("Köşeli", Design(shape="square", size=22, gap=2, close=_RED, minimize=_GRAY, maximize=_GRAY,
                      icons="always", border=False, inactive=False, left=False)),
    ("Sade", Design(shape="plain", size=20, gap=6, close=_RED, minimize=_GRAY, maximize=_GRAY,
                    icons="always", border=False, left=False)),
)


def load():
    design = read(Design(), STORE)
    if design.shape not in dict(SHAPES):
        design.shape = "circle"
    if design.icons not in dict(ICONS):
        design.icons = "always"
    if design.glyphs not in dict(GLYPHS):
        design.glyphs = "own"
    if design.electron not in dict(ELECTRON):
        design.electron = "cover"
    design.size = min(32, max(10, design.size))
    design.gap = min(24, max(0, design.gap))
    return design


# CSS

def _shade(color, amount):
    return tuple(part * (1 - amount) for part in color)


def _css_color(color, alpha=1.0):
    red, green, blue = (round(part * 255) for part in color)
    return f"rgba({red},{green},{blue},{alpha:g})"


def _ink(color):
    """Düğmenin üstündeki simgenin okunur rengi."""
    light = 0.3 * color[0] + 0.59 * color[1] + 0.11 * color[2]
    if light <= 0.5:
        return (1.0, 1.0, 1.0)
    # Siyaha yakın değil, düğmenin kendi renginin koyu ve doygun tonu.
    hue, saturation, value = colorsys.rgb_to_hsv(*color)
    return colorsys.hsv_to_rgb(hue, min(1.0, saturation * 1.4), value * 0.6)


def css(design, version, scope="", backdrop=":backdrop", images=None):
    """version: GTK sürümü. scope ve backdrop önizlemede kullanılır.

    GTK 3 için gereken resim dosyaları images sözlüğüne eklenir.
    """
    size, plain = design.size, design.shape == "plain"
    width = round(size * 1.8) if design.shape == "pill" else size
    radius = {"rounded": f"{round(size * 0.3)}px", "square": "0"}.get(design.shape, "9999px")
    glyph = size if plain else max(6, round(size * 0.62))
    icons = "always" if plain else design.icons
    own = design.glyphs == "own"
    zoom = PLAIN_ZOOM if plain else 1.0
    box = (f"min-width: {width}px; min-height: {size}px; border: none; border-radius: {radius}; "
           "background-image: none; outline-offset: 1px;")
    if own:
        box += (f" background-size: {size}px {size}px; background-position: center; "
                "background-repeat: no-repeat;")
    if version == 4:
        button = f"{scope}windowcontrols > button"
        face = " > image"
        rules = [
            f"{scope}windowcontrols {{ border-spacing: 0; margin: 0; }}",
            f"{button}, {button}:hover, {button}:active, {button}{backdrop} {{ min-width: 0; "
            f"min-height: 0; margin: 0; padding: 4px {design.gap / 2:g}px; border: none; "
            "background: none; box-shadow: none; }",
            f"{button}{face} {{ {box} margin: 0; padding: 0; -gtk-icon-size: {glyph}px; }}",
        ]
        # Mac'teki gibi fare herhangi bir düğmedeyken bütün simgeler görünür.
        shown = f"{scope}windowcontrols:hover > button"
    else:
        # GTK 3 düğme simgesi 16 piksel yer kaplar; küçük düğmede eksi boşlukla sığdırılır.
        # Düğmelerin arasına 6 piksel de GTK'nin kendisi koyar.
        button = f"{scope}button.titlebutton"
        face = ""
        rules = [
            f"{button} {{ {box} margin: 0 {design.gap / 2 - 3:g}px; padding: 0; text-shadow: none; "
            "-gtk-icon-shadow: none; }",
            f"{button} image {{ margin: {min(0, (size - 16) // 2)}px; padding: 0; "
            f"-gtk-icon-transform: scale({glyph / 16:g}); }}",
        ]
        shown = f"{button}:hover"

    def picture(name, mark):
        if not mark:
            return "none"
        if version == 4:
            return glyphs.css_image(name, mark, size, zoom)
        value, files = glyphs.css_files(name, mark, size, IMAGES, zoom)
        if images is not None:
            images.update(files)
        return value

    for name in NAMES:
        color = getattr(design, name)
        ink = color if plain else _ink(color)
        hidden = ink if icons == "always" else None

        def add(selector, state, fill, mark):
            background = "transparent" if plain else _css_color(fill)
            edge = (f"inset 0 0 0 1px {_css_color(_shade(fill, 0.14))}"
                    if design.border and not plain else "none")
            image = f"background-image: {picture(name, mark)}; " if own else ""
            visible = _css_color(mark) if mark and not own else "transparent"
            rules.append(f"{selector}.{name}{state}{face} {{ background-color: {background}; "
                         f"{image}box-shadow: {edge}; color: {visible}; }}")
            if own and name == "maximize" and mark and not scope:
                rules.append(f".maximized {selector}.{name}{state}{face} "
                             f"{{ background-image: {picture('restore', mark)}; }}")

        add(button, "", color, hidden)
        if design.inactive:
            gray = (0.7, 0.7, 0.72)
            add(button, backdrop, gray, None if icons != "always"
                else (0.6, 0.6, 0.62) if plain else _ink(gray))
        else:
            add(button, backdrop, color, hidden)
        over = ink if icons != "never" else None
        for state in ("", backdrop):
            add(shown, state, color, over)
            pressed = _shade(color, 0.18)
            add(button, f"{state}:hover:active", pressed, pressed if plain else over)
    return "\n".join(rules) + "\n"


# Kullanıcı dosyaları

def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"))


def _hook(folder):
    """gtk.css dosyasının sonuna bizim dosyayı ekler."""
    main = folder / "gtk.css"
    if main.is_symlink():
        # Bağlantının gösterdiği tema dosyası değişmesin diye araya kendi dosyamız girer.
        target = os.readlink(main)
        text = f'{LINKED}{json.dumps(target)} */\n@import url("{(folder / target).as_uri()}");\n'
        main.unlink()
    else:
        text = main.read_text(encoding="utf-8") if main.exists() else ""
    if IMPORT not in text:
        text += ("\n" if text and not text.endswith("\n") else "") + IMPORT + "\n"
        main.write_text(text, encoding="utf-8")


def _unhook(folder):
    main = folder / "gtk.css"
    if main.is_file() and not main.is_symlink():
        text = main.read_text(encoding="utf-8")
        if IMPORT in text:
            text = text.replace(IMPORT + "\n", "").replace(IMPORT, "")
            first, _, rest = text.partition("\n")
            if first.startswith(LINKED) and rest.count("\n") == 1:
                target = json.loads(first[len(LINKED):-len(" */")])
                main.unlink()
                main.symlink_to(target)
            elif text.strip():
                main.write_text(text, encoding="utf-8")
            else:
                main.unlink()
    (folder / CSS).unlink(missing_ok=True)
    shutil.rmtree(folder / IMAGES, ignore_errors=True)


def installed():
    return any((config_home() / folder / CSS).exists() for folder in TOOLKITS)


def has_flatpak():
    return bool(shutil.which("flatpak"))


def _flatpak_access(wanted, ours):
    """Tema klasörlerini Flatpak uygulamalarına salt okunur açar ya da bizim açtığımızı kapatır.

    Bizim eklediğimiz izinlerin listesini döndürür.
    """
    home = os.environ.get("FLATPAK_USER_DIR") or data_home() / "flatpak"
    path = Path(home, "overrides", "global")
    keys = GLib.KeyFile()
    try:
        keys.load_from_file(str(path), GLib.KeyFileFlags.KEEP_COMMENTS)
        current = list(keys.get_string_list("Context", "filesystems"))
    except GLib.Error:
        current = []
    if wanted:
        granted = {entry.split(":")[0] for entry in current}
        added = [entry for entry in FLATPAK if entry.split(":")[0] not in granted]
        result, ours = current + added, sorted({*ours, *added})
    else:
        result, ours = [entry for entry in current if entry not in ours], []
    if result != current:
        if result:
            keys.set_string_list("Context", "filesystems", result)
        else:
            keys.remove_key("Context", "filesystems")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(keys.to_data()[0], encoding="utf-8")
    return ours


def _previous():
    try:
        data = json.loads((data_home() / "atolye" / PREVIOUS).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_previous(data):
    path = data_home() / "atolye" / PREVIOUS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def layout(design):
    return settings.build_button_layout(design.show_minimize, design.show_maximize, design.left)


def apply(design, gsettings):
    write(design, STORE)
    previous = _previous()
    if not installed():
        value = gsettings.get_user_value("button-layout")
        previous["layout"] = value.unpack() if value else None
        _save_previous(previous)
    for name, version in TOOLKITS.items():
        folder = config_home() / name
        folder.mkdir(parents=True, exist_ok=True)
        images = {}
        text = css(design, version, images=images)
        shutil.rmtree(folder / IMAGES, ignore_errors=True)
        for file, data in images.items():
            (folder / IMAGES).mkdir(exist_ok=True)
            (folder / IMAGES / file).write_bytes(data)
        (folder / CSS).write_text(text, encoding="utf-8")
        _hook(folder)
    if has_flatpak():
        previous["flatpak"] = _flatpak_access(design.flatpak, previous.get("flatpak", []))
        _save_previous(previous)
    gsettings.set_string("button-layout", layout(design))


def apply_electron(design):
    """Kendi düğmesini çizen uygulamalar. Kurulu programları taradığı için biraz sürebilir."""
    if design.electron == "off":
        electron.restore()
        return []
    plain, colors = design.shape == "plain", {}
    for name in NAMES:
        color = getattr(design, name)
        ink = color if plain else _ink(color)
        colors[name] = tuple("#" + "".join(f"{round(part * 255):02x}" for part in value)
                             for value in (color, _shade(color, 0.14), ink))
    return electron.apply(design, colors, design.electron == "cover")


def restore(gsettings):
    for name in TOOLKITS:
        _unhook(config_home() / name)
    electron.restore()
    previous = _previous()
    if previous.get("flatpak"):
        _flatpak_access(False, previous["flatpak"])
    if isinstance(previous.get("layout"), str):
        gsettings.set_string("button-layout", previous["layout"])
    else:
        gsettings.reset("button-layout")
    (data_home() / "atolye" / PREVIOUS).unlink(missing_ok=True)


def preset(index, design):
    """Hazır örneği verir; uygulama seçimleri kullanıcının kalır."""
    return replace(PRESETS[index][1], flatpak=design.flatpak, electron=design.electron)
