from __future__ import annotations

import itertools
import math

from ..models import Design, Label, Machine, Pad
from .plan import Plan, box

Box = tuple[float, float, float, float]

# Common legible minimum, used when the maker publishes none.
TEXT, PEN = 0.8, 0.12
SIZES = (1.0, 0.9, 0.8)
ROOM = 0.15


def _pad_box(pad: Pad) -> Box:
    a = math.radians(pad.rotation)
    w = abs(pad.width * math.cos(a)) + abs(pad.height * math.sin(a))
    h = abs(pad.width * math.sin(a)) + abs(pad.height * math.cos(a))
    if pad.polygons:
        reach = max(math.hypot(x, y) for loop in pad.polygons for x, y in loop)
        w = h = 2 * reach
    return pad.x - w / 2, pad.y - h / 2, pad.x + w / 2, pad.y + h / 2


def _hit(a: Box, b: Box, room: float) -> bool:
    return (
        a[0] < b[2] + room and b[0] < a[2] + room and a[1] < b[3] + room and b[1] < a[3] + room
    )


def _spots(body: Box, w: float, h: float):
    """Text centres around a body, nearest and most central first."""
    x0, y0, x1, y1 = body
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    found = []
    for away in (0.0, 0.4, 0.8, 1.4, 2.0):
        gap = ROOM + away
        for part in (0.0, -0.5, 0.5, -1.0, 1.0):
            along_x, along_y = part * max(x1 - x0, w) / 2, part * max(y1 - y0, h) / 2
            found += [
                (cx + along_x, y0 - gap - h / 2), (cx + along_x, y1 + gap + h / 2),
                (x0 - gap - w / 2, cy + along_y), (x1 + gap + w / 2, cy + along_y),
            ]  # fmt: skip
    return found


def _strokes(silk: list, layer: str) -> list[Box]:
    """Boxes that cover the silkscreen drawings on a layer."""
    found = []
    for item in silk:
        if item.layer != layer:
            continue
        r, points = item.width / 2, list(item.points)
        runs = [points] if item.filled else [[a, b] for a, b in itertools.pairwise(points)]
        for run in runs:
            xs, ys = [p[0] for p in run], [p[1] for p in run]
            # A slanted line is cut up, or its box would cover far more than its ink.
            slant = min(max(xs) - min(xs), max(ys) - min(ys))
            n = 1 if item.filled else math.ceil(slant / 0.5) or 1
            (ax, ay), (bx, by) = run[0], run[-1]
            for k in range(n):
                if n > 1:
                    xs = [ax + (bx - ax) * t / n for t in (k, k + 1)]
                    ys = [ay + (by - ay) * t / n for t in (k, k + 1)]
                found.append((min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r))
    return found


def label(
    plan: Plan, design: Design, machine: Machine, silk: list = ()
) -> tuple[Design, list[str]]:
    """The design with each reference text in a free spot by its part, and the refs left hidden."""
    outline = design.board.outline[0]
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    frame = (min(xs), min(ys), max(xs), max(ys))
    least = max(TEXT, machine.min_text or 0)
    pen = max(PEN, machine.min_text_width or 0)
    sizes = [s for s in SIZES if s >= least] or [least]
    bodies, sides = {}, {}
    for part in design.parts:
        at, (x0, y0, x1, y1) = part.placement, box(plan.part(part.ref))
        flip = -1 if at.side == "bottom" else 1
        a = math.radians(at.rotation)
        corners = [
            (at.x + x * math.cos(a) + flip * y * math.sin(a),
             at.y + flip * y * math.cos(a) - x * math.sin(a))
            for x in (x0, x1) for y in (y0, y1)
        ]  # fmt: skip
        px, py = [c[0] for c in corners], [c[1] for c in corners]
        bodies[part.ref] = (min(px), min(py), max(px), max(py))
        sides[part.ref] = at.side
    taken: dict[str, list[Box]] = {}
    for side, layer in (("top", "F"), ("bottom", "B")):
        taken[side] = [b for r, b in bodies.items() if sides[r] == side]
        taken[side] += [
            _pad_box(p) for p in design.board.pads
            if p.drill or any(n in (f"{layer}.Cu", f"{layer}.Mask", "*.Cu", "*.Mask") for n in p.layers)
        ]  # fmt: skip
        taken[side] += _strokes(silk, f"{layer}.SilkS")
        # Text on a via hole is unreadable even where mask covers the copper.
        taken[side] += [
            (v.x - v.size / 2, v.y - v.size / 2, v.x + v.size / 2, v.y + v.size / 2)
            for v in design.board.vias
        ]  # fmt: skip
    chosen, hidden = {}, []
    # Parts with the least space around them choose first.
    crowd = {
        r: sum(_hit(b, o, 2) for o in taken[sides[r]]) for r, b in bodies.items()
    }  # fmt: skip
    for ref in sorted(bodies, key=lambda r: (-crowd[r], r)):
        others = [b for r, b in bodies.items() if r != ref and sides[r] == sides[ref]]
        found = _place(ref, bodies[ref], taken[sides[ref]], frame, sizes, pen, others)
        if found is None:
            hidden.append(ref)
            x0, y0, x1, y1 = bodies[ref]
            found = Label(x=round((x0 + x1) / 2, 3), y=round((y0 + y1) / 2, 3), size=sizes[-1],
                          thickness=pen, hidden=True)  # fmt: skip
        else:
            taken[sides[ref]].append(_text_box(ref, found))
        chosen[ref] = found
    parts = [p.model_copy(update={"label": chosen[p.ref]}) for p in design.parts]
    return design.model_copy(update={"parts": parts}), sorted(hidden)


def _text_box(ref: str, at: Label) -> Box:
    # KiCad's stroke font is at most about one text size wide per letter.
    w, h = len(ref) * at.size + at.thickness, at.size + at.thickness
    if at.rotation % 180:
        w, h = h, w
    return at.x - w / 2, at.y - h / 2, at.x + w / 2, at.y + h / 2


def _away(a: Box, b: Box) -> float:
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def _place(
    ref: str, body: Box, taken: list[Box], frame: Box, sizes: list[float], pen: float,
    others: list[Box],
) -> Label | None:  # fmt: skip
    # First only where the text is clearly nearer to its own part than to any other.
    for clear in (0.3, 0.0, -math.inf):
        for size, turn in itertools.product(sizes, (0, 90)):
            thick = max(pen, round(size * 0.15, 3))
            one = Label(x=0, y=0, size=size, thickness=thick, rotation=turn)
            x0, y0, x1, y1 = _text_box(ref, one)
            for x, y in _spots(body, x1 - x0, y1 - y0):
                spot = (x + x0, y + y0, x + x1, y + y1)
                inside = (
                    spot[0] >= frame[0] + ROOM and spot[1] >= frame[1] + ROOM
                    and spot[2] <= frame[2] - ROOM and spot[3] <= frame[3] - ROOM
                )  # fmt: skip
                if not inside or any(_hit(spot, t, 0.05) for t in taken):
                    continue
                if all(_away(spot, o) >= _away(spot, body) + clear for o in others):
                    return one.model_copy(update={"x": round(x, 3), "y": round(y, 3)})
    return None
