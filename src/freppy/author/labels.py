from __future__ import annotations

import itertools
import math
import os.path
import re

from ..checks.names import is_ground
from ..models import Design, Finding, Label, Location, Machine, Mark, Pad
from .edge import body
from .errors import finding
from .plan import Plan, PlanPart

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


def _type(machine: Machine) -> tuple[list[float], float]:
    """The text sizes to try, largest first, and the thinnest pen."""
    least = max(TEXT, machine.min_text or 0)
    return [s for s in SIZES if s >= least] or [least], max(PEN, machine.min_text_width or 0)


def _room(
    plan: Plan, design: Design, silk: list
) -> tuple[dict[str, Box], dict[str, str], dict[str, list[Box]]]:
    """What each part covers, its side, and everything on a side that no text may touch."""
    bodies, sides = {}, {}
    for part in design.parts:
        sides[part.ref] = part.placement.side
        if known := plan.part(part.ref):
            bodies[part.ref] = body(known, part.placement)
        else:
            # A wire link is labelled at its first landing.
            pad = next(p for p in design.board.pads if p.ref == part.ref)
            bodies[part.ref] = _pad_box(pad)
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
    for part in design.parts:
        shown = [part.label] if part.label and not part.label.hidden else []
        taken[part.placement.side] += [
            *(_text_box(part.ref, t) for t in shown), *(_text_box(m.text, m) for m in part.marks)
        ]  # fmt: skip
    return bodies, sides, taken


_WIRED = re.compile(r"Connector(?:_Generic)?:(?:Conn_\d|Screw_Terminal)")
Row = list[tuple[str, float, float]]


def printed(plan: Plan, part: PlanPart) -> dict[str, str]:
    """What stands beside each pin of a connector that takes single wires."""
    if part.ref[0] != "J" or part.ref[:2] == "JP" or not _WIRED.match(part.symbol):
        return {}
    owner = plan.net_of()
    nets = {n: owner[part.ref, n] for n in part.numbers if (part.ref, n) in owner}
    signals = {v for v in nets.values() if v[0] not in "+-" and not is_ground(v)}
    # K1_COM, K1_NO and K1_NC of one terminal are read as COM, NO and NC.
    head = os.path.commonprefix(sorted(signals)).rpartition("_")
    cut = len(head[0]) + 1 if len(signals) > 1 and head[1] else 0
    return {n: v[cut:] if v in signals else v for n, v in nets.items()}


def mark_pins(
    plan: Plan, design: Design, machine: Machine, silk: list = ()
) -> tuple[Design, dict[str, list[str]]]:
    """The design with the name of every wired pin beside its connector, and those without room."""
    sizes, pen = _type(machine)
    bodies, sides, taken = _room(plan, design, silk)
    marks, lost = {}, {}
    for part in plan.parts:
        names = printed(plan, part)
        side = sides.get(part.ref)
        spots = {p.number: (p.x, p.y) for p in design.board.pads if p.ref == part.ref and p.number in names}
        if not spots:
            continue
        others = [b for r, b in bodies.items() if r != part.ref and sides[r] == side]
        found = {}
        for row in _rows(spots, bodies[part.ref]):
            tries = (
                _beside(row, names, bodies[part.ref], away, size, pen, turn, taken[side], others,
                        design.board.outline[0])
                for size in sizes for turn in (0, 90) for away in (0.0, 0.4, 0.8, 1.4, 2.0)
                if set(row[1]) - set(found)
            )  # fmt: skip
            best = max(tries, key=len, default={})
            new = {n: m for n, m in best.items() if n not in found}
            found |= new
            taken[side] += [_text_box(m.text, m) for m in new.values()]
        marks[part.ref] = [found[n] for n in names if n in found]
        if left := [f"{n} ({names[n]})" for n in names if n not in found]:
            lost[part.ref] = left
    parts = [p.model_copy(update={"marks": marks.get(p.ref, [])}) for p in design.parts]
    return design.model_copy(update={"parts": parts}), lost


def _rows(spots: dict[str, tuple[float, float]], body: Box) -> list[tuple[int, dict[str, float]]]:
    """For each side of the body, the pins that reach it first, by their place along that side."""
    found = []
    for side in range(4):
        across, sign = side % 2, 1 if side < 2 else -1
        nearest: dict[float, tuple[float, str]] = {}
        for n, at in spots.items():
            along, depth = round(at[1 - across], 1), sign * (at[across] - body[side])
            nearest[along] = min(nearest.get(along, (math.inf, "")), (depth, n))
        # A name at the end of a row could mean any pin of it.
        if len(nearest) > 1 or len(spots) == 1:
            row = {n: spots[n][1 - across] for _, n in nearest.values()}
            found.append((min(d for d, _ in nearest.values()), side, row))
    found.sort(key=lambda x: (-len(x[2]), x[0], x[1]))
    return [(side, row) for _, side, row in found]


def _beside(
    row: tuple[int, dict[str, float]], names: dict[str, str], body: Box, away: float, size: float, pen: float,
    turn: int, taken: list[Box], others: list[Box], edge: list[tuple[float, float]],
) -> dict[str, Mark]:  # fmt: skip
    """The names that fit on one side of a connector, each straight out from its pin."""
    side, pins = row
    across, sign = side % 2, -1 if side < 2 else 1
    found, held = {}, []
    for n, along in pins.items():
        one = Mark(x=0, y=0, rotation=turn, size=size, thickness=max(pen, round(size * 0.15, 3)),
                   text=names[n])  # fmt: skip
        x0, y0, x1, y1 = _text_box(one.text, one)
        middle = body[side] + sign * (ROOM + away + (y1 - y0 if across else x1 - x0) / 2)
        x, y = (along, middle) if across else (middle, along)
        spot = (x + x0, y + y0, x + x1, y + y1)
        if any(_hit(spot, t, 0.05) for t in taken) or any(_hit(spot, t, 0.3) for t in held):
            continue
        if _on_board(spot, edge) and all(_away(spot, o) >= _away(spot, body) for o in others):
            found[n] = one.model_copy(update={"x": round(x, 3), "y": round(y, 3)})
            held.append(spot)
    return found


def label(
    plan: Plan, design: Design, machine: Machine, silk: list = ()
) -> tuple[Design, list[str], dict[str, list[str]]]:
    """The design with its reference texts and pin names in free spots.

    Also the refs left hidden, and the pin names of each connector that found no room.
    """
    # A wrong wire does more harm than a missing reference, so the pin names choose first.
    design, lost = mark_pins(plan, design, machine, silk)
    return *_label(plan, design, machine, silk), lost


def _label(
    plan: Plan, design: Design, machine: Machine, silk: list
) -> tuple[Design, list[str]]:
    outline = design.board.outline[0]
    sizes, pen = _type(machine)
    bodies, sides, taken = _room(plan, design, silk)
    chosen, hidden = {}, []
    # Parts with the least space around them choose first.
    crowd = {
        r: sum(_hit(b, o, 2) for o in taken[sides[r]]) for r, b in bodies.items()
    }  # fmt: skip
    for ref in sorted(bodies, key=lambda r: (-crowd[r], r)):
        others = [b for r, b in bodies.items() if r != ref and sides[r] == sides[ref]]
        found = _place(ref, bodies[ref], taken[sides[ref]], outline, sizes, pen, others)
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


def under_parts(plan: Plan, design: Design) -> list[Finding]:
    """Landings of wire links that a part covers, so that no iron reaches them."""
    known = {p.ref for p in plan.parts}
    bodies = [(p, body(plan.part(p.ref), p.placement)) for p in design.parts if p.ref in known]
    found = []
    for pad in design.board.pads:
        if pad.ref in known or not pad.drill:
            continue
        for part, over in bodies:
            if _hit(_pad_box(pad), over, -0.01):
                title = f"Wire link {pad.ref} ends under {part.ref}"
                found.append(
                    finding("author.wire-under-part", title, "It cannot be soldered there.",
                            key=f"{pad.ref}-{pad.number}", locations=[Location(ref=pad.ref, net=pad.net)])
                )  # fmt: skip
    return found


def _text_box(ref: str, at: Label) -> Box:
    # KiCad's stroke font is at most about one text size wide per letter.
    w, h = len(ref) * at.size + at.thickness, at.size + at.thickness
    if at.rotation % 180:
        w, h = h, w
    return at.x - w / 2, at.y - h / 2, at.x + w / 2, at.y + h / 2


def _away(a: Box, b: Box) -> float:
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def _on_board(spot: Box, edge: list[tuple[float, float]]) -> bool:
    """Whether the text lies inside the board edge with some room to spare."""
    x0, y0, x1, y1 = spot[0] - ROOM, spot[1] - ROOM, spot[2] + ROOM, spot[3] + ROOM
    x, y, inside = (x0 + x1) / 2, (y0 + y1) / 2, False
    for (ax, ay), (bx, by) in zip(edge, [*edge[1:], edge[0]], strict=True):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        # Clip this piece of the edge to the box; what is left of it runs through the text.
        low, high = 0.0, 1.0
        for start, step, least, most in ((ax, bx - ax, x0, x1), (ay, by - ay, y0, y1)):
            if abs(step) < 1e-12:
                low, high = (low, high) if least < start < most else (1.0, 0.0)
                continue
            a, b = sorted(((least - start) / step, (most - start) / step))
            low, high = max(low, a), min(high, b)
        if low < high:
            return False
    return inside


def _place(
    ref: str, body: Box, taken: list[Box], edge: list[tuple[float, float]], sizes: list[float], pen: float,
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
                if any(_hit(spot, t, 0.05) for t in taken) or not _on_board(spot, edge):
                    continue
                if all(_away(spot, o) >= _away(spot, body) + clear for o in others):
                    return one.model_copy(update={"x": round(x, 3), "y": round(y, 3)})
    return None
