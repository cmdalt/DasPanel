"""Fare imleci temasını çizer ve Xcursor biçiminde kullanıcının klasörüne yazar.

Çizimler 32 birimlik bir kare üzerinde tanımlanır ve istenen boyuta ölçeklenir.
"""

import json
import math
import shutil
import struct
import sys
import tempfile
from array import array
from dataclasses import dataclass
from pathlib import Path

import cairo

from .design import data_home, read, write

SHAPES = (
    ("soft", "Yumuşak ok"),
    ("classic", "Klasik ok"),
    ("sharp", "İnce ok"),
    ("triangle", "Üçgen"),
    ("drop", "Damla"),
    ("dot", "Daire"),
    ("ring", "Halka"),
)
# Aynı adlı tema yeniden yüklenmediği için her uygulamada öteki ad kullanılır.
THEMES = ("Atolye-imlec-1", "Atolye-imlec-2")
MARK = "atolye.json"  # klasörün bize ait olduğunu gösterir
STORE = "imlec.json"
PREVIOUS = "imlec-onceki.json"
MIN_SIZE, MAX_SIZE = 16, 128
FRAMES, FRAME_MS = 16, 60
UNIT = 32


class CursorError(Exception):
    pass


@dataclass
class Design:
    shape: str = "soft"
    color: tuple = (0.31, 0.53, 0.92)
    outline: tuple = (1.0, 1.0, 1.0)
    outline_width: float = 0.0
    roundness: int = 60  # yüzde
    relief: bool = True
    shadow: bool = True
    size: int = 32


def load():
    design = read(Design(), STORE)
    if design.shape not in dict(SHAPES):
        design.shape = "soft"
    design.size = min(MAX_SIZE, max(MIN_SIZE, design.size))
    design.roundness = min(100, max(0, design.roundness))
    design.outline_width = min(3.0, max(0.0, design.outline_width))
    return design


def save(design):
    write(design, STORE)


# Biçimler. Her parça bir çizim işlevi ve değerleridir; grow kenar çizgisi payıdır.

def _corner(points, index, radius):
    """Köşenin yayını verir: başlangıç, bitiş, merkez, yarıçap, en uç nokta."""
    x, y = points[index]
    vectors = []
    for px, py in (points[index - 1], points[(index + 1) % len(points)]):
        length = math.hypot(px - x, py - y)
        vectors.append(((px - x) / length, (py - y) / length, length))
    (ax, ay, alen), (bx, by, blen) = vectors
    half = math.acos(max(-1.0, min(1.0, ax * bx + ay * by))) / 2
    radius = min(radius, min(alen, blen) * 0.48 * math.tan(half))
    run, reach = radius / math.tan(half), radius / math.sin(half)
    mx, my = ax + bx, ay + by
    norm = math.hypot(mx, my) or 1.0
    mx, my = mx / norm, my / norm
    return ((x + ax * run, y + ay * run), (x + bx * run, y + by * run),
            (x + mx * reach, y + my * reach), radius,
            (x + mx * (reach - radius), y + my * (reach - radius)))


def poly(points, radii):
    def draw(ctx, grow):
        ctx.new_path()
        for index, radius in enumerate(radii):
            start, end, (cx, cy), r, _tip = _corner(points, index, radius)
            ctx.line_to(*start)
            first = math.atan2(start[1] - cy, start[0] - cx)
            last = math.atan2(end[1] - cy, end[0] - cx)
            if r > 0.01:
                turn = (last - first + math.pi) % (2 * math.pi) - math.pi
                (ctx.arc if turn > 0 else ctx.arc_negative)(cx, cy, r, first, last)
        ctx.close_path()
        ctx.fill_preserve()
        _stroke(ctx, 2 * grow)
    return draw


def line(points, width):
    def draw(ctx, grow):
        ctx.new_path()
        for point in points:
            ctx.line_to(*point)
        _stroke(ctx, width + 2 * grow)
    return draw


def disc(x, y, radius):
    def draw(ctx, grow):
        ctx.new_path()
        ctx.arc(x, y, radius + grow, 0, 2 * math.pi)
        ctx.fill()
    return draw


def arc(x, y, radius, width, start=0.0, end=2 * math.pi):
    def draw(ctx, grow):
        ctx.new_path()
        ctx.arc(x, y, radius, start, end)
        _stroke(ctx, width + 2 * grow)
    return draw


def _stroke(ctx, width):
    if width > 0:
        ctx.set_line_width(width)
        ctx.stroke()
    ctx.new_path()


ARROWS = {  # köşeler ve en büyük yuvarlaklık yarıçapları; ilk köşe uçtur
    "soft": (((2, 1.5), (29.5, 16.2), (15.5, 19.6), (7.2, 31)), (2.6, 3.4, 9, 3.2)),
    "classic": (((5, 1.5), (23.5, 19.8), (15.6, 20.4), (19.4, 28.4), (14.8, 30.4), (11, 22.4),
                 (5, 27.6)), (1.6, 2.4, 1.2, 2, 2, 1.2, 2.4)),
    "sharp": (((3, 2), (28.5, 11.5), (16.2, 16.4), (11.6, 29)), (1.4, 2, 3, 2)),
    "triangle": (((4, 1.5), (26, 18), (4.5, 29.5)), (2.6, 4.6, 4.6)),
}


def pointer_shape(design):
    """Ana imlecin parçaları ve tıklama noktası."""
    if design.shape in ARROWS:
        points, radii = ARROWS[design.shape]
        radii = [r * design.roundness / 100 for r in radii]
        return [poly(points, radii)], _corner(points, 0, radii[0])[4]
    if design.shape == "drop":
        # Uçtan çıkan iki teğet daireyle birleşir.
        cx, cy, r, tip = 17.5, 17.5, 9.5, (3, 3)
        angle = math.atan2(tip[1] - cy, tip[0] - cx)
        spread = math.acos(r / math.hypot(tip[0] - cx, tip[1] - cy))
        sides = [(cx + r * math.cos(angle + s), cy + r * math.sin(angle + s))
                 for s in (spread, -spread)]
        points = (tip, sides[0], (cx, cy), sides[1])
        radii = (2.4 * design.roundness / 100, 0, 0, 0)
        return [poly(points, radii), disc(cx, cy, r)], _corner(points, 0, radii[0])[4]
    if design.shape == "dot":
        return [disc(16, 16, 9)], (16, 16)
    return [arc(16, 16, 9, 3.4), disc(16, 16, 1.7)], (16, 16)


def _turned(points, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(16 + (x - 16) * c - (y - 16) * s, 16 + (x - 16) * s + (y - 16) * c)
            for x, y in points]


def _arrows(design, *angles, bar=False):
    """Ortadan dışa bakan oklar; bar ortaya bölme çizgisi koyar."""
    round_ = design.roundness / 100
    parts = []
    for angle in angles:
        parts.append(poly(_turned(((29.5, 16), (22, 23), (22, 9)), angle),
                          [r * round_ for r in (1.4, 1.8, 1.8)]))
        parts.append(line(_turned(((19.5 if bar else 16, 16), (23, 16)), angle), 3.4))
    if bar:
        parts.append(line(_turned(((16, 6), (16, 26)), angles[0]), 2.8))
    return parts


def _hand(tops, thumb):
    """Eli ve parmak aralarındaki çizgileri verir."""
    columns = (11.8, 16.2, 20.6, 25)
    parts = [line(((x, top), (x, 21)), 4.5) for x, top in zip(columns, tops)]
    parts.append(poly(((9.55, 16), (27.25, 16), (27.25, 24.5), (24.5, 30), (13.5, 30), (9.55, 24)),
                      (1, 1, 5, 3, 3, 4)))
    parts.append(line(thumb, 4.4))
    gaps = [line(((x + 2.2, max(a, b) + 0.6), (x + 2.2, 19.5)), 0.8)
            for x, a, b in zip(columns, tops, tops[1:])]
    return parts, gaps


# Boyama

def _fit(design):
    """Kenar çizgisi ve gölge kareden taşmasın diye uygulanan küçültme."""
    return 0.97 - design.outline_width / 18


def _mask(parts, px, grow=0.0, fit=1.0):
    surface = cairo.ImageSurface(cairo.FORMAT_A8, px, px)
    ctx = cairo.Context(surface)
    ctx.scale(px / UNIT, px / UNIT)
    ctx.translate(UNIT / 2 * (1 - fit), UNIT / 2 * (1 - fit))
    ctx.scale(fit, fit)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    for draw in parts:
        draw(ctx, grow)
    return surface


def _edge(mask, px, dx, dy):
    """Biçim (dx, dy) kadar kaydırıldığında açıkta kalan yeri verir."""
    surface = cairo.ImageSurface(cairo.FORMAT_A8, px, px)
    ctx = cairo.Context(surface)
    ctx.paint()
    ctx.set_operator(cairo.OPERATOR_DEST_OUT)
    ctx.mask_surface(mask, dx, dy)
    return surface


def _mix(color, other, amount):
    return tuple(a + (b - a) * amount for a, b in zip(color, other))


def contrast(color):
    red, green, blue = color
    return (0.1, 0.1, 0.1) if 0.3 * red + 0.59 * green + 0.11 * blue > 0.6 else (1.0, 1.0, 1.0)


def _paint(ctx, px, parts, design, details=(), thin=False):
    unit, fit = px / UNIT, _fit(design)
    # Kenarsız ince biçimler aynı renkteki zeminde kaybolmasın.
    width = max(design.outline_width, 0.9) if thin else design.outline_width
    body = _mask(parts, px, fit=fit)
    full = _mask(parts, px, width, fit) if width else body
    if design.shadow:
        for ring, alpha in ((0.5, 0.05), (1.1, 0.025)):
            for step in range(8):
                turn = step * math.pi / 4
                ctx.set_source_rgba(0, 0, 0, alpha)
                ctx.mask_surface(full, (0.3 + ring * math.cos(turn)) * unit,
                                 (0.8 + ring * math.sin(turn)) * unit)
    if width:
        ctx.set_source_rgb(*design.outline)
        ctx.mask_surface(full)
    ctx.set_source_rgb(*design.color)
    ctx.mask_surface(body)
    if design.relief:
        # Işık sağ üstten gelir: o kenarlar açılır, sol ve alt kenarlar koyulaşır.
        depth = 0.55 if thin else 1.0
        dark = _mix(design.color, (0.0, 0.0, 0.25), 0.55)
        for color, dx, dy, alpha in ((dark, 0.75, -0.7, 0.3), ((1, 1, 1), -0.45, 0.8, 0.13)):
            ctx.push_group()
            for step in range(1, 6):
                shift = step * 0.42 * depth * unit
                ctx.set_source_rgba(*color, alpha)
                ctx.mask_surface(_edge(body, px, dx * shift, dy * shift))
            ctx.pop_group_to_source()
            ctx.mask_surface(body)
    if details:
        ctx.set_source_rgb(*(design.outline if width else _mix(design.color, (0, 0, 0), 0.4)))
        ctx.mask_surface(_mask(details, px, fit=fit))


def _badge(ctx, px, parts, design):
    """Okun sağ altındaki küçük yuvarlak işaret."""
    ink = contrast(design.color)
    for color, layer in ((ink, [disc(24.5, 24.5, 7.2)]), (design.color, [disc(24.5, 24.5, 6.3)]),
                         (ink, parts)):
        ctx.set_source_rgb(*color)
        ctx.mask_surface(_mask(layer, px))


def _spinner(ctx, px, design, x, y, radius, width, phase):
    start = 2 * math.pi * phase - math.pi / 2
    ink = contrast(design.color)
    ctx.set_source_rgba(*ink, 0.95)
    ctx.mask_surface(_mask([arc(x, y, radius, width * 1.5)], px))
    ctx.set_source_rgba(*design.color, 0.3)
    ctx.mask_surface(_mask([arc(x, y, radius, width)], px))
    ctx.set_source_rgb(*design.color)
    ctx.mask_surface(_mask([arc(x, y, radius, width, start, start + math.pi * 0.6)], px))


def _question():
    return [arc(24.5, 22.8, 1.9, 1.3, -math.pi, math.pi / 2),
            line(((24.5, 24.7), (24.5, 25.6)), 1.3), disc(24.5, 28, 0.85)]


BADGES = {
    "copy": lambda: [line(((24.5, 21.3), (24.5, 27.7)), 1.6), line(((21.3, 24.5), (27.7, 24.5)), 1.6)],
    "alias": lambda: [line(((22, 27), (26.6, 22.4)), 1.5),
                      line(((23.2, 22), (27, 22), (27, 25.8)), 1.5)],
    "context-menu": lambda: [line(((21.6, y), (27.4, y)), 1.3) for y in (22, 24.5, 27)],
    "no-drop": lambda: [line(((22.2, 22.2), (26.8, 26.8)), 1.6),
                        line(((26.8, 22.2), (22.2, 26.8)), 1.6)],
    "help": _question,
}
DIAGONAL = 45
# ad: (parçalar, ince mi); tıklama noktası ortadadır
CENTERED = {
    "text": lambda d: ([line(((16, 6), (16, 26)), 2), line(((12.4, 4.4), (16, 6), (19.6, 4.4)), 2),
                        line(((12.4, 27.6), (16, 26), (19.6, 27.6)), 2)], True),
    "vertical-text": lambda d: (
        [line(_turned(p, 90), 2) for p in (((16, 6), (16, 26)), ((12.4, 4.4), (16, 6), (19.6, 4.4)),
                                           ((12.4, 27.6), (16, 26), (19.6, 27.6)))], True),
    "crosshair": lambda d: ([line(_turned(((16, 3.5), (16, 12)), a), 1.8)
                             for a in (0, 90, 180, 270)] + [disc(16, 16, 1.2)], True),
    "cell": lambda d: ([line(((16, 6), (16, 26)), 5), line(((6, 16), (26, 16)), 5)], False),
    "not-allowed": lambda d: ([arc(16, 16, 10.5, 4), line(((9, 9), (23, 23)), 4)], False),
    "ew-resize": lambda d: (_arrows(d, 0, 180), False),
    "ns-resize": lambda d: (_arrows(d, 90, 270), False),
    "nwse-resize": lambda d: (_arrows(d, DIAGONAL, 180 + DIAGONAL), False),
    "nesw-resize": lambda d: (_arrows(d, -DIAGONAL, 180 - DIAGONAL), False),
    "col-resize": lambda d: (_arrows(d, 0, 180, bar=True), False),
    "row-resize": lambda d: (_arrows(d, 90, 270, bar=True), False),
    "all-scroll": lambda d: (_arrows(d, 0, 90, 180, 270), False),
}
HANDS = {
    "pointer": ((5, 13.5, 14, 15.5), ((6.5, 18.5), (11.5, 24.5)), (11.8, 2.9)),
    "grab": ((7.5, 4.8, 5.6, 8.8), ((5, 17), (11, 24.5)), (16, 16)),
    "grabbing": ((13.2, 12.2, 12.6, 14.2), ((8.2, 19.5), (11, 24)), (16, 16)),
}
ZOOM = {"zoom-in": (((9, 13), (17, 13)), ((13, 9), (13, 17))), "zoom-out": (((9, 13), (17, 13)),)}

ALIASES = {
    "default": "left_ptr arrow top_left_arrow X_cursor dnd-move move",
    "pointer": "hand1 hand2 hand pointing_hand e29285e634086352946a0e7090d73106 "
               "9d800788f1b08800ae810202380a0822",
    "grab": "openhand dnd-none",
    "grabbing": "closedhand",
    "text": "xterm ibeam",
    "wait": "watch",
    "progress": "left_ptr_watch half-busy 08e8e1c95fe2fc01f976f1e063a24ccd "
                "3ecb610c1bf2410f44200f48c40d3599",
    "help": "question_arrow whats_this left_ptr_help d9ce0ab605698f320427677b458ad60b "
            "5c6cd98b3f3ebcb1f9c7f1c204630408",
    "copy": "dnd-copy 1081e37283d90000800003c07f3ef6bf 6407b0e94181790501fd1e167b474872",
    "alias": "link dnd-link 3085a0e285430894940527032f8b26df 640fb0e74195791501fd1ed57b41487f",
    "context-menu": "dnd-ask",
    "not-allowed": "crossed_circle forbidden circle 03b6e0fcb3499374a867c041f52298f0",
    "crosshair": "cross cross_reverse diamond_cross tcross",
    "cell": "plus",
    "all-scroll": "all-resize fleur size_all",
    "ew-resize": "e-resize w-resize left_side right_side sb_h_double_arrow h_double_arrow size_hor",
    "ns-resize": "n-resize s-resize top_side bottom_side sb_v_double_arrow v_double_arrow "
                 "double_arrow size_ver",
    "nwse-resize": "nw-resize se-resize top_left_corner bottom_right_corner bd_double_arrow "
                   "size_fdiag",
    "nesw-resize": "ne-resize sw-resize top_right_corner bottom_left_corner fd_double_arrow "
                   "size_bdiag",
    "col-resize": "split_h",
    "row-resize": "split_v",
}
NAMES = ("default", "wait", "progress", *BADGES, *CENTERED, *HANDS, *ZOOM)


def draw(design, name, px, phase=0.0):
    """İmleci px boyutunda çizer; (yüzey, tıklama noktası) döner."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    ctx = cairo.Context(surface)
    hotspot = (16, 16)
    if name in CENTERED:
        parts, thin = CENTERED[name](design)
        _paint(ctx, px, parts, design, thin=thin)
    elif name in HANDS:
        tops, thumb, hotspot = HANDS[name]
        parts, gaps = _hand(tops, thumb)
        _paint(ctx, px, parts, design, gaps)
    elif name in ZOOM:
        hotspot = (13, 13)
        _paint(ctx, px, [arc(13, 13, 8.4, 3), line(((20, 20), (27, 27)), 4.4)]
               + [line(points, 2) for points in ZOOM[name]], design, thin=True)
    elif name == "wait":
        _spinner(ctx, px, design, 16, 16, 10, 4.4, phase)
    else:
        parts, hotspot = pointer_shape(design)
        _paint(ctx, px, parts, design)
        if name == "progress":
            _spinner(ctx, px, design, 24.5, 24.5, 4.8, 2.6, phase)
        elif name in BADGES:
            _badge(ctx, px, BADGES[name](), design)
    surface.flush()
    fit = _fit(design)
    return surface, tuple(int((16 + (value - 16) * fit) * px / UNIT) for value in hotspot)


# Xcursor dosyaları

def sizes(design, animated=False):
    """Seçilen boyut, ekran ölçekleri için katları ve sık kullanılan boyutlar."""
    # Hareketli imleçler çok yer tuttuğu için onlarda ara ölçekler atlanır.
    factors = (1, 1.5, 2) if animated else (1, 1.25, 1.5, 1.75, 2)
    return sorted({round(design.size * factor) for factor in factors} | {24, 32, 48, 64})


def encode(images):
    """images: (anma boyutu, yüzey, tıklama noktası, süre) listesi."""
    header = struct.pack("<4sIII", b"Xcur", 16, 0x10000, len(images))
    offset, table, chunks = 16 + 12 * len(images), [], []
    for nominal, surface, (x, y), delay in images:
        pixels = array("I", bytes(surface.get_data()))
        if sys.byteorder == "big":
            pixels.byteswap()
        chunk = struct.pack("<9I", 36, 0xFFFD0002, nominal, 1, surface.get_width(),
                            surface.get_height(), x, y, delay) + pixels.tobytes()
        table.append(struct.pack("<III", 0xFFFD0002, nominal, offset))
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join((header, *table, *chunks))


def _cursor_file(design, name):
    frames = FRAMES if name in ("wait", "progress") else 1
    images = []
    for size in sizes(design, frames > 1):
        for frame in range(frames):
            images.append((size, *draw(design, name, size, frame / frames),
                           FRAME_MS if frames > 1 else 0))
    return encode(images)


def export(design, theme):
    """Temayı hazır olunca yerine koyar. Yarım kalan yazma eskisini bozmaz."""
    root = data_home() / "icons"
    target = root / theme
    if target.exists() and not (target / MARK).is_file():
        raise CursorError(f"{target} Atölye'ye ait değil, üzerine yazılmadı")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".atolye-", dir=root) as work:
        fresh = Path(work, theme)
        cursors = fresh / "cursors"
        cursors.mkdir(parents=True)
        for name in NAMES:
            (cursors / name).write_bytes(_cursor_file(design, name))
            for alias in ALIASES.get(name, "").split():
                (cursors / alias).symlink_to(name)
        (fresh / "index.theme").write_text(
            f"[Icon Theme]\nName={theme}\nComment=Atölye ile hazırlandı\nInherits=Adwaita\n",
            encoding="utf-8")
        (fresh / MARK).write_text("{}\n")
        if target.exists():
            shutil.move(target, Path(work, "eski"))
        shutil.move(fresh, target)
    # XWayland uygulamaları yalnızca ~/.icons klasörüne bakar.
    link = Path.home() / ".icons" / theme
    if link.is_symlink() and link.resolve() != target.resolve():
        link.unlink()  # kopuk ya da başka bir klasörü gösteren eski bağlantı
    if not link.exists():
        link.parent.mkdir(exist_ok=True)
        link.symlink_to(target)
    return target


# Masaüstü ayarı

def active(gsettings):
    return gsettings.get_string("cursor-theme") in THEMES


def next_theme(gsettings):
    return THEMES[1] if gsettings.get_string("cursor-theme") == THEMES[0] else THEMES[0]


def _previous_path():
    return data_home() / "atolye" / PREVIOUS


def activate(gsettings, theme, size):
    """Temayı seçer; Atölye'den önceki seçimi geri dönmek için saklar."""
    if not active(gsettings):
        values = {key: value.unpack() if (value := gsettings.get_user_value(key)) else None
                  for key in ("cursor-theme", "cursor-size")}
        path = _previous_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values), encoding="utf-8")
    gsettings.set_int("cursor-size", size)
    gsettings.set_string("cursor-theme", theme)


def restore(gsettings):
    try:
        values = json.loads(_previous_path().read_text(encoding="utf-8"))
        theme, size = values.get("cursor-theme"), values.get("cursor-size")
    except (OSError, ValueError, AttributeError):
        theme = size = None
    if isinstance(theme, str) and theme not in THEMES:
        gsettings.set_string("cursor-theme", theme)
    else:
        gsettings.reset("cursor-theme")
    if isinstance(size, int):
        gsettings.set_int("cursor-size", size)
    else:
        gsettings.reset("cursor-size")
