"""İmleç çizimlerinin ortak parçaları: çizgi, daire, köşeleri yuvarlak çokgen ve maske.

Çizimler 32 birimlik bir kare üzerinde tanımlanır ve istenen boyuta ölçeklenir.
"""

import math

import cairo

UNIT = 32


# Biçimler. Her parça bir çizim işlevi ve değerleridir; grow kenar çizgisi payıdır.

def corner(points, index, radius):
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
            start, end, (cx, cy), r, _tip = corner(points, index, radius)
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


def turned(points, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(16 + (x - 16) * c - (y - 16) * s, 16 + (x - 16) * s + (y - 16) * c)
            for x, y in points]


def shrink(design):
    """Kenar çizgisi ve gölge kareden taşmasın diye uygulanan küçültme."""
    return 0.97 - design.outline_width / 18


def mask(parts, px, grow=0.0, fit=1.0):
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


def mix(color, other, amount):
    return tuple(a + (b - a) * amount for a, b in zip(color, other))
