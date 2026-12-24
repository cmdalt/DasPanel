"""Açılış animasyonunun karelerini çizer ve kurulacak klasörü hazırlar."""

import io
import json
import math
import os
import shutil
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import cairo
from gi.repository import GdkPixbuf, GLib

from .boot import LOGO_GAP, MAX_FRAMES

STYLES = (
    ("dots", "Dönen noktalar"),
    ("ring", "Dönen halka"),
    ("bar", "Kayan çubuk"),
    ("wave", "Dalgalanan noktalar"),
    ("gif", "Kendi GIF dosyam"),
)
TICKS = 2  # Plymouth saniyede yaklaşık 50 kez yeniler; kare başına 2 -> 25 kare/sn
FPS = 50 // TICKS
MAX_GIF_SIDE = 600


class DesignError(Exception):
    pass


@dataclass
class Design:
    style: str = "dots"
    logo: str = ""  # boşsa logo yok
    gif: str = ""
    background: tuple = (0.0, 0.0, 0.0)
    color: tuple = (1.0, 1.0, 1.0)
    logo_size: int = 160  # piksel, yükseklik
    size: int = 96  # animasyon, piksel
    seconds: float = 1.6  # bir turun süresi


def _store():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "atolye" / "acilis.json"


def load():
    """Son tasarımı okur; bozuk alanlar yerine varsayılan kullanılır."""
    design = Design()
    try:
        data = json.loads(_store().read_text(encoding="utf-8"))
        for field in fields(Design):
            default, value = getattr(design, field.name), data.get(field.name)
            if isinstance(default, tuple):
                if isinstance(value, list) and len(value) == 3:
                    setattr(design, field.name, tuple(min(1.0, max(0.0, float(c))) for c in value))
            elif isinstance(default, str):
                if isinstance(value, str):
                    setattr(design, field.name, value)
            elif isinstance(value, (int, float)):
                setattr(design, field.name, type(default)(value))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if design.style not in dict(STYLES):
        design.style = "dots"
    return design


def save(design):
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(design), indent=2), encoding="utf-8")


def _surface(pixbuf):
    ok, data = pixbuf.save_to_bufferv("png", [], [])
    if not ok:
        raise DesignError("Resim dönüştürülemedi")
    return cairo.ImageSurface.create_from_png(io.BytesIO(data))


def load_logo(design):
    if not design.logo:
        return None
    try:
        return _surface(GdkPixbuf.Pixbuf.new_from_file_at_scale(
            design.logo, design.logo_size * 4, design.logo_size, True))
    except GLib.Error as error:
        raise DesignError(f"Logo açılamadı: {error.message}") from error


def _gif_frames(design):
    if not design.gif:
        raise DesignError("Önce bir GIF dosyası seçin.")
    try:
        animation = GdkPixbuf.PixbufAnimation.new_from_file(design.gif)
    except GLib.Error as error:
        raise DesignError(f"GIF açılamadı: {error.message}") from error
    width, height = animation.get_width(), animation.get_height()
    # Boyut ayarı GIF yüksekliğidir; en-boy oranı korunur.
    scale = min(design.size / height, MAX_GIF_SIDE / width)
    size = max(1, round(width * scale)), max(1, round(height * scale))

    def scaled(pixbuf):
        return _surface(pixbuf.scale_simple(*size, GdkPixbuf.InterpType.BILINEAR))

    if animation.is_static_image():
        return [scaled(animation.get_static_image())]
    # Bir turun uzunluğu kare gecikmeleri toplanarak bulunur, sonra eşit aralıkla örneklenir.
    now = GLib.TimeVal()
    now.tv_sec = now.tv_usec = 0
    iterator = animation.get_iter(now)
    frames, elapsed, limit = [], 0, MAX_FRAMES * 1000 // FPS
    first = None
    while elapsed < limit:
        pixbuf = iterator.get_pixbuf()
        pixels = pixbuf.get_pixels()
        delay = iterator.get_delay_time()
        if first is None:
            first = pixels
        elif pixels == first and len(frames) > 1:
            break  # başa döndü
        frames.append((elapsed, scaled(pixbuf)))
        if delay < 0:
            break  # son karede duruyor
        elapsed += max(delay, 20)
        now.tv_sec, now.tv_usec = elapsed // 1000, elapsed % 1000 * 1000
        iterator.advance(now)
    result, index = [], 0
    for step in range(max(1, min(MAX_FRAMES, round(elapsed * FPS / 1000)))):
        while index + 1 < len(frames) and frames[index + 1][0] <= step * 1000 / FPS:
            index += 1
        result.append(frames[index][1])
    return result


def _draw(style, size, phase, color):
    width = size * 3 if style in ("bar", "wave") else size
    height = max(8, size // 12) if style == "bar" else size // 2 if style == "wave" else size
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    red, green, blue = color
    if style == "dots":
        for i in range(8):
            age = (phase * 8 - i) % 8 / 8
            angle = math.tau * i / 8 - math.pi / 2
            ctx.set_source_rgba(red, green, blue, 1 - 0.85 * age)
            ctx.arc(size / 2 + size * 0.38 * math.cos(angle),
                    size / 2 + size * 0.38 * math.sin(angle), size * 0.085, 0, math.tau)
            ctx.fill()
    elif style == "ring":
        ctx.set_line_width(size * 0.09)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_source_rgba(red, green, blue, 0.18)
        ctx.arc(size / 2, size / 2, size * 0.42, 0, math.tau)
        ctx.stroke()
        start = math.tau * phase - math.pi / 2
        ctx.set_source_rgba(red, green, blue, 1)
        ctx.arc(size / 2, size / 2, size * 0.42, start, start + math.tau * 0.28)
        ctx.stroke()
    elif style == "bar":
        def capsule(x, length):
            r = height / 2
            ctx.new_path()
            ctx.arc(x + r, r, r, math.pi / 2, math.pi * 1.5)
            ctx.arc(x + length - r, r, r, -math.pi / 2, math.pi / 2)
            ctx.close_path()
        capsule(0, width)
        ctx.set_source_rgba(red, green, blue, 0.18)
        ctx.fill()
        length = width * 0.3
        capsule((width - length) * (1 - math.cos(math.tau * phase)) / 2, length)
        ctx.set_source_rgba(red, green, blue, 1)
        ctx.fill()
    else:
        for i in range(5):
            lift = max(0.0, math.sin(math.tau * (phase - i * 0.1)))
            ctx.set_source_rgba(red, green, blue, 0.4 + 0.6 * lift)
            ctx.arc(width * (i + 1) / 6, height * (0.8 - 0.6 * lift), size * 0.08, 0, math.tau)
            ctx.fill()
    return surface


def render(design):
    """Bir tur animasyonun kareleri."""
    if design.style == "gif":
        return _gif_frames(design)
    count = max(2, min(MAX_FRAMES, round(design.seconds * FPS)))
    return [_draw(design.style, int(design.size), i / count, design.color) for i in range(count)]


def compose(design, logo, frame, width, height, scale):
    """Ekran önizlemesi. Yerleşim, Plymouth betiğindekiyle aynıdır."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*design.background)
    ctx.paint()
    ctx.scale(scale, scale)
    center, middle = width / scale / 2, height / scale / 2
    top = middle - frame.get_height() / 2
    if logo:
        top = middle - (logo.get_height() + LOGO_GAP + frame.get_height()) / 2
        ctx.set_source_surface(logo, center - logo.get_width() / 2, top)
        ctx.paint()
        top += logo.get_height() + LOGO_GAP
    ctx.set_source_surface(frame, center - frame.get_width() / 2, top)
    ctx.paint()
    surface.flush()
    return surface


def _entry():
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 360, 40)
    ctx = cairo.Context(surface)
    for x, y, start in ((352, 8, -0.5), (352, 32, 0), (8, 32, 0.5), (8, 8, 1)):
        ctx.arc(x, y, 7.5, start * math.pi, (start + 0.5) * math.pi)
    ctx.close_path()
    ctx.set_source_rgba(1, 1, 1, 0.92)
    ctx.fill_preserve()
    ctx.set_source_rgba(0, 0, 0, 0.35)
    ctx.set_line_width(1)
    ctx.stroke()
    return surface


def _bullet():
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 12, 12)
    ctx = cairo.Context(surface)
    ctx.arc(6, 6, 5, 0, math.tau)
    ctx.set_source_rgb(0, 0, 0)
    ctx.fill()
    return surface


def export(design):
    """Kurulacak dosyaları hazırlar ve klasörün yolunu döndürür."""
    frames, logo = render(design), load_logo(design)
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    folder = Path(base) / "atolye" / "acilis"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for index, frame in enumerate(frames):
        frame.write_to_png(str(folder / f"frame-{index}.png"))
    if logo:
        logo.write_to_png(str(folder / "logo.png"))
    _entry().write_to_png(str(folder / "entry.png"))
    _bullet().write_to_png(str(folder / "bullet.png"))
    (folder / "theme.json").write_text(json.dumps({
        "frames": len(frames), "ticks": TICKS,
        "background": list(design.background), "logo": logo is not None}))
    return folder
