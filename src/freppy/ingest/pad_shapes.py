from __future__ import annotations

import math
from itertools import pairwise

from freppy.models import Pad

from .geometry import Point, arc, bezier, place, r6
from .sexpr import Sexpr, atom, atoms, child, children, numbers

Loop = list[Point]

_CHORD_ERROR = 0.002
_CORNERS = {
    "top_left": (-1, -1),
    "top_right": (1, -1),
    "bottom_right": (1, 1),
    "bottom_left": (-1, 1),
}


def _sweep(center: Point, radius: float, first: float, sweep: float) -> Loop:
    step = 2 * math.acos(max(1 - _CHORD_ERROR / radius, 0.5)) if radius > 0 else math.pi
    steps = max(2, math.ceil(abs(sweep) / step))
    return [
        (
            r6(center[0] + radius * math.cos(first + sweep * i / steps)),
            r6(center[1] + radius * math.sin(first + sweep * i / steps)),
        )
        for i in range(steps + 1)
    ]


def _disc(center: Point, radius: float) -> Loop:
    return _sweep(center, radius, 0, math.tau)[:-1]


def _capsule(a: Point, b: Point, width: float) -> Loop:
    if math.dist(a, b) < 1e-9:
        return _disc(a, width / 2)
    along = math.atan2(b[1] - a[1], b[0] - a[0])
    return [
        *_sweep(b, width / 2, along - math.pi / 2, math.pi),
        *_sweep(a, width / 2, along + math.pi / 2, math.pi),
    ]


def _ring(center: Point, radius: float, width: float) -> list[Loop]:
    """An unfilled circle as two halves, so no loop needs a hole."""
    inner, outer = radius - width / 2, radius + width / 2
    if inner <= 0:
        return [_disc(center, outer)]
    return [
        _sweep(center, outer, first, math.pi) + _sweep(center, inner, first + math.pi, -math.pi)
        for first in (0.0, math.pi)
    ]


def rounded_rect(
    width: float,
    height: float,
    radius: float = 0.0,
    chamfer: float = 0.0,
    chamfered: frozenset[str] = frozenset(),
) -> Loop:
    w, h = width / 2, height / 2
    radius = min(radius, w, h)
    points: Loop = []
    for i, (name, (sx, sy)) in enumerate(_CORNERS.items()):
        if name in chamfered and chamfer > 0:
            cut = [(sx * w, sy * (h - chamfer)), (sx * (w - chamfer), sy * h)]
            points += [(r6(x), r6(y)) for x, y in (cut if sx * sy > 0 else cut[::-1])]
        elif radius > 0 and name not in chamfered:
            center = (sx * (w - radius), sy * (h - radius))
            points += _sweep(center, radius, math.pi + i * math.pi / 2, math.pi / 2)
        else:
            points.append((r6(sx * w), r6(sy * h)))
    return points


def _trapezoid(width: float, height: float, dx: float, dy: float) -> Loop:
    w, h, tx, ty = width / 2, height / 2, dx / 2, dy / 2
    corners = [(-w - ty, h + tx), (w + ty, h - tx), (w - ty, -h + tx), (-w + ty, -h - tx)]
    return [(r6(x), r6(y)) for x, y in corners]


def _point(node: Sexpr, name: str) -> Point:
    x, y = (numbers(child(node, name)) + [0.0, 0.0])[:2]
    return x, y


def _arc(node: Sexpr) -> Loop:
    return arc(_point(node, "start"), _point(node, "mid"), _point(node, "end"), _CHORD_ERROR)


def _listed_points(node: Sexpr) -> Loop:
    points: Loop = []
    for item in children(child(node, "pts") or [], "xy", "arc"):
        if item[0] == "arc":
            points += _arc(item)
        else:
            x, y = numbers(item)[:2]
            points.append((x, y))
    return points


def drawn_copper(node: Sexpr, hairline_fills: bool = False) -> list[Loop]:
    """Filled polygons for one graphic, in the coordinates the graphic is written in."""
    pen = numbers(child(node, "width")) or numbers(child(child(node, "stroke") or [], "width"))
    width = max(pen[0], 0.0) if pen else 0.0
    fill = atoms(child(node, "fill"))
    kind = node[0].partition("_")[2]
    filled = (
        fill[0] in ("yes", "solid") if fill else kind == "poly" or (hairline_fills and width == 0)
    )
    if kind == "circle":
        center = _point(node, "center")
        radius = math.dist(center, _point(node, "end"))
        if filled:
            return [_disc(center, radius + width / 2)]
        return _ring(center, radius, width) if width else []

    closed = kind in ("rect", "poly")
    if kind == "line":
        points = [_point(node, "start"), _point(node, "end")]
    elif kind == "arc":
        points = _arc(node)
    elif kind == "rect":
        (x1, y1), (x2, y2) = _point(node, "start"), _point(node, "end")
        points = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    elif kind in ("poly", "curve"):
        points = _listed_points(node)
        if kind == "curve" and len(points) == 4:
            points = bezier(points, 32)
    else:
        return []
    loops = [points] if closed and filled and len(points) > 2 else []
    if width:
        path = points + points[:1] if closed else points
        loops += [_capsule(a, b, width) for a, b in pairwise(path)]
    return loops


def _outline(pad: Pad, node: Sexpr) -> None:
    short = min(pad.width, pad.height)
    if pad.shape == "circle":
        pad.height = pad.width
        pad.corner = r6(pad.width / 2)
    elif pad.shape == "oval":
        pad.corner = r6(short / 2)
    elif pad.shape == "roundrect":
        ratio = (numbers(child(node, "roundrect_rratio")) or [0.0])[0]
        pad.corner = r6(short * min(max(ratio, 0.0), 0.5))
        cut = (numbers(child(node, "chamfer_ratio")) or [0.0])[0]
        corners = frozenset(atoms(child(node, "chamfer")))
        # KiCad leaves a listed corner square when the chamfer ratio is zero.
        if corners:
            pad.polygons = [rounded_rect(pad.width, pad.height, pad.corner, short * cut, corners)]
    elif pad.shape == "trapezoid":
        delta = numbers(child(node, "rect_delta"))
        if len(delta) > 1 and any(delta):
            pad.polygons = [_trapezoid(pad.width, pad.height, *delta[:2])]
    elif pad.shape == "custom":
        if atom(child(node, "options") or [], "anchor") == "circle":
            pad.height = pad.width
            pad.corner = r6(pad.width / 2)
        pad.polygons = [rounded_rect(pad.width, pad.height, pad.corner)]
        for item in child(node, "primitives") or []:
            if isinstance(item, list):
                pad.polygons += drawn_copper(item, hairline_fills=True)


def read_pad(node: Sexpr) -> Pad | None:
    """A `(pad ...)` node in its footprint's frame, or None when it has no area.

    Layers are as written in the file, wildcards included.
    """
    number, kind, shape = (atoms(node) + ["", "", ""])[:3]
    x, y, angle = (numbers(child(node, "at")) + [0.0, 0.0, 0.0])[:3]
    width, height = (numbers(child(node, "size")) + [0.0, 0.0])[:2]
    if width <= 0 or height <= 0:
        return None
    pad = Pad(
        ref="",
        number=number,
        x=x,
        y=y,
        width=width,
        height=height,
        rotation=angle % 360,
        shape=shape,
        layers=atoms(child(node, "layers")) or atoms(child(node, "layer")),
        plated=kind != "np_thru_hole",
    )
    hole = child(node, "drill")
    if hole and kind in ("thru_hole", "np_thru_hole"):
        size = numbers(hole)
        pad.drill = size[0] if size and size[0] > 0 else None
        if pad.drill and len(size) > 1 and size[1] != size[0]:
            pad.drill_height = size[1]
    if hole:
        dx, dy = _point(hole, "offset")
        pad.x, pad.y = place(dx, dy, (x, y), angle)
        if pad.drill:
            pad.drill_offset = (r6(-dx), r6(-dy))
    _outline(pad, node)
    return pad


def pad_loops(pad: Pad) -> list[Loop]:
    """The pad's copper in the coordinates of its x and y."""
    loops = pad.polygons or [rounded_rect(pad.width, pad.height, pad.corner)]
    return [[place(x, y, (pad.x, pad.y), pad.rotation) for x, y in loop] for loop in loops]


def is_bare_hole(pad: Pad) -> bool:
    if pad.plated or not pad.drill or pad.polygons:
        return False
    tall = pad.drill_height or pad.drill
    return pad.width <= pad.drill + 1e-6 and pad.height <= tall + 1e-6


def polygon_anchor(loop: Loop) -> Point:
    """A point inside the loop: the middle of its box, or of its widest span nearby."""
    xs, ys = [p[0] for p in loop], [p[1] for p in loop]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    levels = sorted(set(ys))
    rows = [(a + b) / 2 for a, b in pairwise(levels) if b - a > 1e-6]
    for y in [cy, *sorted(rows, key=lambda v: abs(v - cy))]:
        cuts = sorted(
            x1 + (x2 - x1) * (y - y1) / (y2 - y1)
            for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1], strict=True)
            if (y1 > y) != (y2 > y)
        )
        spans = list(zip(cuts[::2], cuts[1::2], strict=False))
        if y == cy and any(a < cx < b for a, b in spans):
            return r6(cx), r6(cy)
        if y != cy and spans:
            a, b = max(spans, key=lambda s: s[1] - s[0])
            return r6((a + b) / 2), r6(y)
    return r6(cx), r6(cy)
