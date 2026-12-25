"""Pencere düğmelerinin simgeleri. Şekilleri simge temasına bağlı değildir.

Mac düğmeleri gibi: ince eksi, köşelere bakan iki dolu üçgen ve ince çarpı. Ölçüler düğmenin
boyuna orandır; çizgi hiçbir boyda bir pikselden ince olmaz.
"""

import base64
import io
from functools import lru_cache

import cairo

NAMES = ("close", "minimize", "maximize", "restore")
SCALES = (1, 2, 3)  # -gtk-scaled resimleri sırayla bu ölçeklerde kullanır


def shapes(name, px, zoom=1.0):
    """px boyundaki kareye sığan çokgenler: [(x, y), …] listeleri."""
    size, middle = px * zoom, px / 2
    line = max(1.0, size * 0.065)
    if name == "minimize":
        line = max(1, round(line))
        left, top = round(middle - size * 0.265), (px - line) // 2
        right = px - left
        return [[(left, top), (right, top), (right, top + line), (left, top + line)]]
    if name == "close":
        arm, half = size * 0.2, max(1.1, size * 0.07) / 2 / 2 ** 0.5
        return [[(middle - side * arm - side * half, middle - arm + half),
                 (middle - side * arm + side * half, middle - arm - half),
                 (middle + side * arm + side * half, middle + arm - half),
                 (middle + side * arm - side * half, middle + arm + half)][::side]
                for side in (1, -1)]  # aynı yönde: yoksa kolların kesiştiği yer boş kalır
    if name == "maximize":
        far, near = size * 0.24, size * 0.1
        corner = [(-near, -far), (far, -far), (far, near)]
    else:  # restore: üçgenler içeri bakar
        far, near = size * 0.29, size * 0.035
        corner = [(near, -far), (far, -near), (near, -near)]
    return [[(middle + side * x, middle + side * y) for x, y in corner] for side in (1, -1)]


def svg_path(name, px, zoom=1.0):
    return " ".join("M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in shape) + " Z"
                    for shape in shapes(name, px, zoom))


def png(name, color, px, zoom=1.0):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*color)
    for shape in shapes(name, px, zoom):
        ctx.new_sub_path()
        for x, y in shape:
            ctx.line_to(x, y)
        ctx.close_path()
    ctx.fill()
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


@lru_cache(maxsize=256)
def css_image(name, color, px, zoom=1.0):
    """CSS'in içine gömülü resim. GTK 3 gömülü resmi çizmez, ona css_files gerekir."""
    images = (base64.b64encode(png(name, color, px * scale, zoom)).decode() for scale in SCALES)
    return "-gtk-scaled({})".format(
        ", ".join(f'url("data:image/png;base64,{image}")' for image in images))


def css_files(name, color, px, folder, zoom=1.0):
    """(CSS değeri, {dosya adı: içerik}). Adresler CSS dosyasının yanındaki folder içindir."""
    tint = "".join(f"{round(part * 255):02x}" for part in color)
    files = {f"{name}-{tint}-{px * scale}.png": png(name, color, px * scale, zoom)
             for scale in SCALES}
    return "-gtk-scaled({})".format(
        ", ".join(f'url("{folder}/{file}")' for file in files)), files
