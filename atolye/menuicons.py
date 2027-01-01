"""Üst çubuktaki menülerin simgeleri: hazır simgeler ve kullanıcının SVG dosyaları."""

import hashlib
import re
from pathlib import Path
from xml.etree import ElementTree

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib

from . import components
from .design import data_home

SVG = "http://www.w3.org/2000/svg"
MAX_SIZE = 512 * 1024

DEFAULTS = {
    "menu-icon-files": "atolye-mac-folder", "menu-icon-devices": "atolye-mac-devices",
    "menu-icon-timer": "atolye-mac-timer", "menu-icon-github": "atolye-mac-github",
    "menu-icon-terminal": "atolye-menu-terminal", "menu-icon-search": "atolye-menu-search",
    "menu-icon-control-center": "atolye-control-center", "menu-icon-shutdown": "atolye-mac-power",
    "menu-icon-battery": "atolye-battery-100", "menu-icon-wifi": "atolye-wifi-excellent",
    "menu-icon-clock": None,  # saatin yalnızca yazısı vardır
}
# Varsayılanı tek bir simge olmayanların açıklaması
DEFAULT_TEXTS = {
    "menu-icon-battery": "Varsayılan, doluluğa göre değişir",
    "menu-icon-wifi": "Varsayılan, sinyale göre değişir",
    "menu-icon-clock": "Simge yok",
}
BUILTIN = (
    ("atolye-mac-folder", "Klasör"), ("atolye-menu-folder-fill", "Dolu klasör"),
    ("atolye-menu-home", "Ev"), ("atolye-menu-drive", "Disk"),
    ("atolye-menu-document", "Belge"), ("atolye-menu-cloud", "Bulut"),
    ("atolye-mac-devices", "Cihazlar"), ("atolye-mac-phone", "Telefon"),
    ("atolye-menu-laptop", "Dizüstü"), ("atolye-menu-monitor", "Ekran"),
    ("atolye-mac-timer", "Kronometre"), ("atolye-menu-clock", "Saat"),
    ("atolye-menu-hourglass", "Kum saati"), ("atolye-menu-bell", "Zil"),
    ("atolye-mac-github", "GitHub"), ("atolye-menu-code", "Kod"),
    ("atolye-menu-branch", "Dal"), ("atolye-menu-terminal", "Terminal"),
    ("atolye-menu-star", "Yıldız"), ("atolye-menu-heart", "Kalp"),
    ("atolye-menu-bolt", "Şimşek"), ("atolye-menu-grid", "Izgara"),
    ("atolye-menu-menu", "Menü"), ("atolye-menu-search", "Büyüteç"),
    ("atolye-control-center", "Denetim Merkezi"), ("atolye-mac-power", "Güç"),
    ("atolye-battery-100", "Pil"), ("atolye-wifi-excellent", "Wi-Fi"),
)

_SHAPES = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "text", "use"}
_PAINT = re.compile(r"(?<![\w-])(fill|stroke|stop-color|color)(\s*:\s*)([^;}!]+)")


def folder():
    return data_home() / "atolye" / "simgeler"


def builtin_path(name):
    return components.directory() / components.MAC.uuid / "icons" / f"{name}-symbolic.svg"


def chosen(value):
    """Seçilen simgenin dosyası; seçilmediyse ya da dosya yoksa None."""
    name = Path(value).name
    path = folder() / name if name.endswith(".svg") else builtin_path(name)
    return path if name and path.is_file() else None


def find(key, value):
    """Gösterilecek dosya; seçilen simge yoksa öğenin varsayılanı, o da yoksa None.

    GNOME Shell de böyle seçer.
    """
    path = chosen(value)
    if path:
        return path
    return builtin_path(DEFAULTS[key]) if DEFAULTS[key] else None


def _neutral(color):
    """Siyah, beyaz, gri ya da currentColor."""
    color = color.strip().lower()
    if color in ("currentcolor", "black", "white", "gray", "grey"):
        return True
    match = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", color)
    if match:
        digits = match[1] if len(match[1]) == 6 else "".join(c * 2 for c in match[1])
        parts = [int(digits[i:i + 2], 16) for i in (0, 2, 4)]
    else:
        match = re.fullmatch(r"rgb\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)\s*\)", color)
        if not match:
            return False
        parts = [int(part) for part in match.groups()]
    return max(parts) - min(parts) <= 24


def whiten(root):
    """Tek renkli koyu ya da gri simgeyi beyaz yapar; renkli simgelere dokunmaz.

    Yalnızca dolgudan oluşuyorsa True döner: GNOME Shell onu çubuğun yazı rengiyle boyayabilir.
    """
    paints = []  # (özellik, renk)
    styled = False
    for element in root.iter():
        tag = str(element.tag).rpartition("}")[2]
        if tag in ("linearGradient", "radialGradient", "image", "pattern"):
            return False
        paints += [(k, element.get(k)) for k in ("fill", "stroke", "color") if element.get(k)]
        sources = [element.get("style", "")]
        if tag == "style":
            styled = True
            sources.append(element.text or "")
        paints += [(m[1], m[3]) for text in sources for m in _PAINT.finditer(text)]

    def unfilled(element, inherited):
        own = inherited or element.get("fill") or re.search(r"(?<![\w-])fill\s*:", element.get("style", ""))
        if str(element.tag).rpartition("}")[2] in _SHAPES and not own:
            return True
        return any(unfilled(child, own) for child in element)

    clean = [(kind, color.strip().lower()) for kind, color in paints]
    colors = {color for _, color in clean if color not in ("none", "transparent", "inherit")}
    if not styled and unfilled(root, None):
        colors.add("black")  # rengi yazılmamış şekil siyahtır
    if colors & {"currentcolor", "black", "#000", "#000000"}:
        colors = colors - {"currentcolor", "#000", "#000000"} | {"black"}
    if len(colors) > 1 or not all(_neutral(color) for color in colors):
        return False

    def white(color):
        return color if color.strip().lower() in ("none", "transparent", "inherit") else "#ffffff"

    def repaint(text):
        return _PAINT.sub(lambda m: m[1] + m[2] + white(m[3]), text)

    for element in root.iter():
        for key in ("fill", "stroke", "color"):
            if element.get(key):
                element.set(key, white(element.get(key)))
        if element.get("style"):
            element.set("style", repaint(element.get("style")))
        if str(element.tag).rpartition("}")[2] == "style" and element.text:
            element.text = repaint(element.text)
    if not root.get("fill"):
        root.set("fill", "#ffffff")
    return not styled and not any(
        kind == "stroke" and color != "none" or kind == "fill" and color in ("none", "transparent")
        for kind, color in clean)


def store(source):
    """SVG dosyasını saklar ve adını döndürür. Geçersizse ValueError.

    Ad içerikten gelir: aynı adla değişen simgeyi GNOME Shell yeniden yüklemez.
    """
    try:
        with open(source, "rb") as file:
            data = file.read(MAX_SIZE + 1)
    except OSError as error:
        raise ValueError("Dosya okunamadı.") from error
    if len(data) > MAX_SIZE:
        raise ValueError("SVG dosyası 512 KB'den büyük olamaz.")
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, LookupError, ValueError) as error:
        raise ValueError("Bu dosya geçerli bir SVG değil.") from error
    if root.tag != f"{{{SVG}}}svg":
        raise ValueError("Bu dosya geçerli bir SVG değil.")
    symbolic = whiten(root)
    ElementTree.register_namespace("", SVG)
    data = ElementTree.tostring(root, encoding="utf-8")
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
        try:
            loader.write(data)
        finally:
            loader.close()
    except GLib.Error as error:
        raise ValueError("Bu SVG çizilemedi.") from error
    name = hashlib.sha256(data).hexdigest()[:16] + ("-symbolic.svg" if symbolic else ".svg")
    try:
        folder().mkdir(parents=True, exist_ok=True)
        (folder() / name).write_bytes(data)
    except OSError as error:
        raise ValueError("Simge kaydedilemedi.") from error
    return name
