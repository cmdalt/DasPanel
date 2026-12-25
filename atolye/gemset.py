"""Kristal set: her imleci aynı tarzda, yontulmuş taş görünümünde çizer.

Her imleç katmanlardan oluşur. Katman, çizim parçaları ve dolgusudur. Kenar çizgisi ve
gölge, katmanların birleşik dış hattından çıkar.
"""

import colorsys
import math

import cairo

from .strokes import UNIT, arc, disc, line, mask, mix, poly, shrink, turned

LOOK = {"color": (0.13, 0.31, 0.66), "outline": (1.0, 1.0, 1.0), "outline_width": 1.3}
RED, GREEN, YELLOW, BLUE = (0.92, 0.22, 0.32), (0.18, 0.71, 0.46), (0.97, 0.76, 0.1), (0.16, 0.5, 0.95)
WHITE = (1.0, 1.0, 1.0)
CENTER = (16, 16)
BADGE = (24, 24.2)  # okun yanındaki işaretin merkezi

# Taşlar: dış köşeler, iç sırt noktası ve her yüzün aydınlığı (-1 koyu, 1 açık).
ARROW = (((3, 2.5), (17, 16.6), (13.8, 30), (3, 24.6)), (9.6, 18.6), (0.34, -0.12, -0.6, 0.08))
UP = (((16, 2), (24, 17.5), (16, 30), (8, 17.5)), (16, 17.5), (0.2, -0.3, -0.6, 0.34))
KITE = (((30.6, 16), (21.6, 21), (18.9, 16), (21.6, 11)), (22.6, 16), (-0.4, -0.65, 0.05, 0.36))
SMALL = (((30, 16), (25.4, 19.4), (20.8, 16), (25.4, 12.6)), (25.4, 16), (-0.4, -0.6, 0.05, 0.36))


def _place(gem, angle=0, shift=0.0):
    """Sağa bakan taşı kaydırır, sonra imlecin ortası çevresinde döndürür."""
    points, ridge, shades = gem
    moved = [(x + shift, y) for x, y in (*points, ridge)]
    *points, ridge = turned(moved, angle)
    return points, ridge, shades


def _mirror(gem):
    points, ridge, shades = gem
    return [(UNIT - x, y) for x, y in points], (UNIT - ridge[0], ridge[1]), shades


def _tint(color, amount):
    return mix(color, WHITE, amount * 0.42) if amount > 0 else mix(color, (0.02, 0.0, 0.2), -amount * 0.62)


def _gem(gem, radius=0.9):
    """Taşın gövdesi ve yüzleri."""
    points, ridge, shades = gem

    def fill(ctx, design):
        ctx.set_source_rgb(*design.color)
        ctx.paint()
        if not design.relief:
            return
        for index, shade in enumerate(shades):
            ctx.move_to(*ridge)
            ctx.line_to(*points[index])
            ctx.line_to(*points[(index + 1) % len(points)])
            ctx.close_path()
            ctx.set_source_rgb(*_tint(design.color, shade))
            ctx.fill_preserve()
            ctx.set_line_width(0.12)  # yüzler arasında aralık görünmesin
            ctx.stroke()
    return lambda design: ([poly(points, [radius * design.roundness / 100] * len(points))], fill)


def _plain(*parts, color=None):
    """Düz renkli ya da ana rengin yukarıdan aşağı koyulaşan tonuyla dolu katman."""
    def fill(ctx, design):
        if color:
            ctx.set_source_rgb(*color)
        elif design.relief:
            shade = cairo.LinearGradient(0, 3, 0, 29)
            shade.add_color_stop_rgb(0, *_tint(design.color, 0.3))
            shade.add_color_stop_rgb(1, *_tint(design.color, -0.45))
            ctx.set_source(shade)
        else:
            ctx.set_source_rgb(*design.color)
        ctx.paint()
    return lambda design: (list(parts), fill)


def _cut(*parts):
    """Kenar renginde ince ayrıntı."""
    return lambda design: (list(parts), lambda ctx, d: (ctx.set_source_rgb(*d.outline), ctx.paint()))


def _swirl(x, y, radius, width, phase):
    """Rengi çevresinde değişen, dönen halka."""
    def fill(ctx, design):
        hue, light, strength = colorsys.rgb_to_hls(*design.color)
        steps = 48
        for step in range(steps):
            place = step / steps
            wave = 0.5 + 0.5 * math.cos(2 * math.pi * place)
            tone = colorsys.hls_to_rgb((hue - 0.11 * wave) % 1, min(0.72, light + 0.12 + 0.2 * wave),
                                       min(1.0, strength * 1.3))
            start = 2 * math.pi * (place + phase)
            ctx.set_source_rgb(*tone)
            ctx.move_to(x, y)
            ctx.arc(x, y, radius + width, start, start + 2 * math.pi / steps + 0.03)
            ctx.close_path()
            ctx.fill()
    return lambda design: ([arc(x, y, radius, width)], fill)


def _badge(color, *signs):
    return [_plain(disc(*BADGE, 6.2), color=color), _plain(*signs, color=WHITE)]


def _forbidden(x, y, radius, width):
    reach = (radius - width / 4) * math.sqrt(0.5)
    return [_plain(disc(x, y, radius), color=(0.95, 0.96, 0.99)),
            _plain(arc(x, y, radius, width),
                   line(((x - reach, y + reach), (x + reach, y - reach)), width), color=RED)]


def _pair(*angles, center=()):
    return [_gem(_place(KITE, angle)) for angle in angles] + list(center)


def _bar(angle):
    return [_plain(line(turned(((16, 4.5), (16, 27.5)), angle), 1.9))]


def _edge(angle):
    """Kenar çizgisi ve ona bakan taş; açı kenarın yönüdür."""
    return [_plain(line(turned(((28, 6), (28, 26)), angle), 1.9)),
            _gem(_place(KITE, angle, -6.6))]


def _corner(angle):
    """Köşe çizgisi ve ona bakan taş; açı 0 iken köşe sağ alttadır."""
    return [_plain(line(turned(((26.5, 11), (26.5, 26.5), (11, 26.5)), angle), 1.9)),
            _gem(_place(KITE, angle + 45, -3.6))]


def _chain():
    """İç içe geçen iki halka."""
    def link(x, y, first, last):
        c = math.sqrt(0.5)
        def at(u, v):
            return x + (u + v) * c, y + (v - u) * c
        points = [at(1.9 + 2 * math.cos(a), 2 * math.sin(a)) for a in
                  (math.radians(d) for d in range(-90, 91, 15))]
        points += [at(-1.9 + 2 * math.cos(a), 2 * math.sin(a)) for a in
                   (math.radians(d) for d in range(90, 271, 15))]
        return line(points[first:last] if last else points + points[:1], 1.7)
    return [_plain(link(26.3, 21.9, 0, None)), _plain(link(21.7, 26.5, 0, None))]


def _hand(tops, thumb):
    columns = (11.8, 16.2, 20.6, 25)
    fingers = [line(((x, top), (x, 21)), 3.7) for x, top in zip(columns, tops)]
    palm = poly(((9.95, 16.5), (26.85, 16.5), (26.85, 27), (25, 29.5), (12.5, 29.5), (9.95, 26)),
                (0.5, 0.5, 2.5, 2, 2.5, 3))
    return [_plain(*fingers, palm, line(thumb, 3.9))]


GRAB = ((8, 5, 5.8, 9), ((5.4, 18), (11.8, 25.5)))
GRABBING = ((12.4, 11, 11.8, 13.8), ((8.6, 18.5), (11.5, 25)))
POINT = [_plain(line(((13, 5), (13, 20)), 4.4), line(((6.4, 19.5), (12.5, 25.5)), 4.2),
                poly(((10.8, 13.5), (15.2, 13.5), (26.5, 16.5), (26.5, 26), (24, 29.5), (13.5, 29.5),
                      (10.8, 25)), (0.5, 0.5, 2.2, 2.5, 2, 2, 2)))]
NIB = ((5, 27), (7.8, 15), (15, 9.5), (22.5, 17), (17, 24.2))


def _lens(*signs):
    return [_plain(line(((19.5, 19.5), (27.4, 27.4)), 3.6)), _plain(disc(13, 13, 9)),
            _plain(*signs, color=WHITE)]


MINUS, PLUS = line(((9, 13), (17, 13)), 2.2), line(((13, 9), (13, 17)), 2.2)
BX, BY = BADGE
DOT = _plain(disc(16, 16, 2.5), color=BLUE)
IBEAM = (((16, 6), (16, 26)), ((12.6, 5), (19.4, 5)), ((12.6, 27), (19.4, 27)))

# ad: (katmanlar, tıklama noktası); None ana okun ucudur
CURSORS = {
    "default": ([_gem(ARROW)], None),
    "alias": ([_gem(ARROW), *_chain()], None),
    "dnd-no-drop": ([_gem(ARROW), *_forbidden(*BADGE, 5.1, 2.1)], None),
    "context-menu": ([_gem(ARROW), *_badge(BLUE, *(
        line(((BX - 3, BY + y), (BX + 3, BY + y)), 1.2) for y in (-2.5, 0, 2.5)))], None),
    "copy": ([_gem(ARROW), *_badge(GREEN, line(((BX - 3.2, BY), (BX + 3.2, BY)), 1.7),
                                   line(((BX, BY - 3.2), (BX, BY + 3.2)), 1.7))], None),
    "help": ([_gem(ARROW), *_badge(YELLOW, arc(BX, BY - 1.5, 1.9, 1.4, -math.pi, math.pi / 2),
                                   line(((BX, BY + 0.4), (BX, BY + 1.1)), 1.4),
                                   disc(BX, BY + 3.5, 0.9))], None),
    "move": ([_gem(_place(SMALL, a)) for a in (0, 90, 180, 270)] + [DOT], CENTER),
    "all-scroll": (_pair(0, 90, 180, 270, center=[DOT]), CENTER),
    "grab": (_hand(*GRAB), CENTER),
    "grabbing": (_hand(*GRABBING), CENTER),
    "no-drop": ([*_hand(*GRABBING), *_forbidden(24.2, 24.2, 5.1, 2.1)], CENTER),
    "pointer": (POINT, (13, 3)),
    "not-allowed": (_forbidden(16, 16, 11, 3.6), CENTER),
    "color-picker": ([
        _plain(line(((6, 26), (17.5, 14.5)), 4.6)), _plain(disc(22.4, 9.6, 6)),
        _plain(line(((14, 11.4), (20.6, 18)), 3.2)),
        _cut(line(((7, 25), (14, 18)), 1.7))], (4.5, 27.5)),
    "pencil": ([
        _plain(poly(NIB, (0.6, 3, 0.8, 0.8, 3))),
        _plain(line(((18.4, 6.4), (25.6, 13.6)), 4)),
        _cut(line(((6, 26), (13.6, 18.4)), 0.9), disc(14.4, 17.6, 1.7))], (5, 27)),
    "ew-resize": (_pair(0, 180, center=[DOT]), CENTER),
    "ns-resize": (_pair(90, 270, center=[DOT]), CENTER),
    "nwse-resize": (_pair(45, 225, center=[DOT]), CENTER),
    "nesw-resize": (_pair(-45, 135, center=[DOT]), CENTER),
    "col-resize": (_pair(0, 180, center=_bar(0)), CENTER),
    "row-resize": (_pair(90, 270, center=_bar(90)), CENTER),
    "text": ([_plain(*(line(p, 1.8) for p in IBEAM))], CENTER),
    "vertical-text": ([_plain(*(line(turned(p, 90), 1.8) for p in IBEAM))], CENTER),
    "e-resize": (_edge(0), (28, 16)),
    "s-resize": (_edge(90), (16, 28)),
    "w-resize": (_edge(180), (4, 16)),
    "n-resize": (_edge(270), (16, 4)),
    "se-resize": (_corner(0), (26.5, 26.5)),
    "sw-resize": (_corner(90), (5.5, 26.5)),
    "nw-resize": (_corner(180), (5.5, 5.5)),
    "ne-resize": (_corner(270), (26.5, 5.5)),
    "up-arrow": ([_gem(UP), _cut(disc(16, 19, 2.2))], (16, 2.5)),
    "right_ptr": ([_gem(_mirror(ARROW))], (28.7, 3)),
    "zoom-in": (_lens(MINUS, PLUS), (13, 13)),
    "zoom-out": (_lens(MINUS), (13, 13)),
    "crosshair": ([_plain(*(line(turned(((16, 3.5), (16, 11.5)), a), 1.8)
                            for a in (0, 90, 180, 270))), _plain(disc(16, 16, 1.4), color=BLUE)], CENTER),
    "cell": ([_plain(line(((16, 7), (16, 25)), 4.6), line(((7, 16), (25, 16)), 4.6))], CENTER),
}
NAMES = ("wait", "progress", *CURSORS)
ALIASES = {
    "move": "fleur size_all",
    "all-scroll": "all-resize",
    "default": "left_ptr arrow top_left_arrow X_cursor dnd-move",
    "color-picker": "dropper",
    "pencil": "draft",
    "e-resize": "right_side", "w-resize": "left_side",
    "n-resize": "top_side", "s-resize": "bottom_side",
    "nw-resize": "top_left_corner", "ne-resize": "top_right_corner",
    "sw-resize": "bottom_left_corner", "se-resize": "bottom_right_corner",
    "up-arrow": "up_arrow center_ptr sb_up_arrow",
    "right_ptr": "draft_large top_right_arrow",
}


def _layers(name, phase):
    if name == "wait":
        return [_swirl(16, 16, 10, 4.4, phase)], CENTER
    if name == "progress":
        return [_gem(ARROW), _swirl(*BADGE, 4.7, 2.5, phase)], None
    return CURSORS[name]


def draw(design, name, px, phase=0.0):
    """İmleci px boyutunda çizer; (yüzey, 32 birimlik karedeki tıklama noktası) döner."""
    layers, hotspot = _layers(name, phase)
    layers = [layer(design) for layer in layers]
    fit, unit, width = shrink(design), px / UNIT, design.outline_width
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    ctx = cairo.Context(surface)
    whole = mask([part for parts, _fill in layers for part in parts], px, width, fit)
    if design.shadow:
        for ring, alpha in ((0.5, 0.045), (1.1, 0.02)):
            for step in range(8):
                turn = step * math.pi / 4
                ctx.set_source_rgba(0.05, 0.08, 0.25, alpha)
                ctx.mask_surface(whole, (0.2 + ring * math.cos(turn)) * unit,
                                 (0.7 + ring * math.sin(turn)) * unit)
    for index, (parts, fill) in enumerate(layers):
        # Üstteki katman alttakinden kenar çizgisiyle ayrılır.
        if width and (index == 0 or _outlined(name, index)):
            ctx.set_source_rgb(*design.outline)
            ctx.mask_surface(whole if index == 0 else mask(parts, px, width * 0.8, fit))
        ctx.push_group()
        ctx.save()
        ctx.scale(unit, unit)
        ctx.translate(UNIT / 2 * (1 - fit), UNIT / 2 * (1 - fit))
        ctx.scale(fit, fit)
        fill(ctx, design)
        ctx.restore()
        ctx.pop_group_to_source()
        ctx.mask_surface(mask(parts, px, 0.0, fit))
    surface.flush()
    # Ucun yuvarlaklığı kadar içeride.
    return surface, hotspot or (3.4, 3.2)


def _outlined(name, index):
    return (name, index) in {("alias", 1), ("alias", 2), ("no-drop", 1), ("pencil", 1),
                             ("color-picker", 1), ("color-picker", 2)}
