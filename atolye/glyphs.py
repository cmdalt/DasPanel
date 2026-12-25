"""Pencere düğmelerinin simgeleri. Şekilleri simge temasına bağlı değildir.

Yollar 16 birimlik karededir ve Papirus simge temasının şekillerini izler (GPL-3).
"""

import base64
import io
from functools import lru_cache

import cairo

PATHS = {
    "close": "M 5 4 C 4.45 4 4 4.45 4 5 C 4 5.27 4.11 5.52 4.29 5.71 L 6.59 8 L 4.29 10.29 "
             "C 4.11 10.48 4 10.74 4 11 C 4 11.55 4.45 12 5 12 C 5.27 12 5.52 11.9 5.71 11.71 "
             "L 8 9.41 L 10.29 11.71 C 10.48 11.9 10.74 12 11 12 C 11.55 12 12 11.55 12 11 "
             "C 12 10.74 11.9 10.48 11.71 10.29 L 9.41 8 L 11.71 5.71 C 11.9 5.52 12 5.27 12 5 "
             "C 12 4.45 11.55 4 11 4 C 10.74 4 10.48 4.11 10.29 4.29 L 8 6.59 L 5.71 4.29 "
             "C 5.52 4.11 5.27 4 5 4 Z",
    "minimize": "M 5 10 L 11 10 L 11 12 L 5 12 Z",
    "maximize": "M 7 4 C 7 4 7 6 9 6 L 9.5 6 C 9.78 6 10 6.22 10 6.5 L 10 7 C 10 9 12 9 12 9 "
                "L 12 5 C 12 4.45 11.55 4 11 4 Z "
                "M 4 7 L 4 11 C 4 11.55 4.45 12 5 12 L 9 12 C 9 12 9 10 7 10 L 6.5 10 "
                "C 6.22 10 6 9.78 6 9.5 L 6 9 C 5.97 7.14 4 7 4 7 Z",
    "restore": "M 5 4 C 4.45 4 4 4.45 4 5 L 4 11 C 4 11.55 4.45 12 5 12 L 11 12 "
               "C 11.55 12 12 11.55 12 11 L 12 5 C 12 4.45 11.55 4 11 4 Z "
               "M 6.5 7 L 9.5 7 C 9.78 7 10 7.22 10 7.5 L 10 9.5 C 10 9.78 9.78 10 9.5 10 "
               "L 6.5 10 C 6.22 10 6 9.78 6 9.5 L 6 7.5 C 6 7.22 6.22 7 6.5 7 Z",
}
_POINTS = {"M": 2, "L": 2, "C": 6, "Z": 0}


def _trace(ctx, path):
    draw = {"M": ctx.move_to, "L": ctx.line_to, "C": ctx.curve_to, "Z": ctx.close_path}
    parts = iter(path.split())
    for command in parts:
        draw[command](*(float(next(parts)) for _ in range(_POINTS[command])))


def png(name, color, px):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    ctx = cairo.Context(surface)
    ctx.scale(px / 16, px / 16)
    ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    ctx.set_source_rgb(*color)
    _trace(ctx, PATHS[name])
    ctx.fill()
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


SCALES = (1, 2, 3)  # -gtk-scaled resimleri sırayla bu ölçeklerde kullanır


@lru_cache(maxsize=256)
def css_image(name, color, px):
    """CSS'in içine gömülü resim. GTK 3 gömülü resmi çizmez, ona css_files gerekir."""
    images = (base64.b64encode(png(name, color, px * scale)).decode() for scale in SCALES)
    return "-gtk-scaled({})".format(
        ", ".join(f'url("data:image/png;base64,{image}")' for image in images))


def css_files(name, color, px, folder):
    """(CSS değeri, {dosya adı: içerik}). Adresler CSS dosyasının yanındaki folder içindir."""
    tint = "".join(f"{round(part * 255):02x}" for part in color)
    files = {f"{name}-{tint}-{px * scale}.png": png(name, color, px * scale) for scale in SCALES}
    return "-gtk-scaled({})".format(
        ", ".join(f'url("{folder}/{file}")' for file in files)), files
