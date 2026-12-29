from __future__ import annotations

import math

import numpy as np

from ..models import Design, Outline
from .plan import Plan, PlanPart, box

Point = tuple[float, float]
Box = tuple[float, float, float, float]
SIDES = ("left", "top", "right", "bottom")
# How far a drawn arc may differ from the true one.
FINE = 0.005


def _arc(cx: float, cy: float, r: float, start: int, turn: int) -> list[Point]:
    """Points on a circle from `start` over `turn`, both in quarter turns, ends included."""
    step = 2 * math.acos(max(0.0, 1 - FINE / r)) if r > FINE else math.pi / 2
    # Whole quarters, so that a circle reaches its full width and height.
    n = turn * max(2, math.ceil(math.pi / 2 / step))
    angles = [(start + turn * k / n) * math.pi / 2 for k in range(n + 1)]
    return [(round(cx + r * math.cos(a), 4), round(cy + r * math.sin(a), 4)) for a in angles]


def rounded(x0: float, y0: float, x1: float, y1: float, corner: float) -> list[Point]:
    r = min(corner, (x1 - x0) / 2, (y1 - y0) / 2)
    if r <= FINE:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    spots = ((x0 + r, y0 + r, 2), (x1 - r, y0 + r, 3), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 1))
    points = [p for cx, cy, start in spots for p in _arc(cx, cy, r, start, 1)]
    return [p for k, p in enumerate(points) if p != points[k - 1]]


def loop_of(outline: Outline) -> list[Point]:
    """The edge of an exact outline, with its bounding box starting at (0, 0)."""
    if outline.shape == "rect":
        return rounded(0, 0, outline.width, outline.height, outline.corner)
    if outline.shape == "circle":
        r = outline.width / 2
        return _arc(r, r, r, 0, 4)[:-1]
    left, top = (min(p[k] for p in outline.points) for k in (0, 1))
    points = [(round(x - left, 4), round(y - top, 4)) for x, y in outline.points]
    return [p for k, p in enumerate(points) if p != points[k - 1]]


def size_of(loop: list[Point]) -> tuple[float, float]:
    xs, ys = zip(*loop, strict=True)
    return max(xs) - min(xs), max(ys) - min(ys)


def area_of(loop: list[Point]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(loop, [*loop[1:], loop[0]], strict=True))) / 2


def outline_problem(outline: Outline) -> str:
    """Why an outline cannot be a board edge, or an empty string."""
    numbers = [outline.width or 0, outline.height or 0, *(c for p in outline.points for c in p)]
    if not all(math.isfinite(n) and abs(n) <= 10_000 for n in numbers):
        return "the outline has numbers that are not finite or far too large"
    if outline.shape != "polygon":
        return ""
    from ..frep.program import _crosses_itself

    loop = loop_of(outline)
    if len(loop) < 3 or min(size_of(loop)) < 1:
        return "the outline has no area"
    if _crosses_itself(loop):
        return "the outline crosses or touches itself"
    return ""


def turned(part: PlanPart, at, points: list[Point]) -> list[Point]:
    """Points of the part frame on the board, as KiCad places them."""
    a, flip = math.radians(at.rotation), -1 if at.side == "bottom" else 1
    return [
        (at.x + x * math.cos(a) + flip * y * math.sin(a),
         at.y + flip * y * math.cos(a) - x * math.sin(a))
        for x, y in points
    ]  # fmt: skip


def body(part: PlanPart, at) -> Box:
    """What the part covers on the board: its courtyard and pads."""
    x0, y0, x1, y1 = box(part)
    points = turned(part, at, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _hull(plan: Plan, design: Design, facing: dict[str, str], extra: float) -> list[Box]:
    """Boxes around everything on the board, without what hangs over in front of a connector.

    Copper grows by `extra`, which it needs beyond the margin.
    """
    found = []
    for part in plan.parts:
        b = list(body(part, design.part(part.ref).placement))
        if part.ref in facing:
            k = SIDES.index(facing[part.ref])
            pads = [_pad(p)[k] for p in design.board.pads if p.ref == part.ref]
            b[k] = (min if k < 2 else max)(pads) if pads else b[(k + 2) % 4]
        found.append(tuple(b))
    copper = [_pad(p) for p in design.board.pads]
    copper += [
        (min(t.x1, t.x2) - t.width / 2, min(t.y1, t.y2) - t.width / 2,
         max(t.x1, t.x2) + t.width / 2, max(t.y1, t.y2) + t.width / 2) for t in design.board.tracks
    ]  # fmt: skip
    copper += [
        (v.x - v.size / 2, v.y - v.size / 2, v.x + v.size / 2, v.y + v.size / 2)
        for v in design.board.vias
    ]
    return found + [(a - extra, b - extra, c + extra, d + extra) for a, b, c, d in copper]


def _pad(pad) -> Box:
    a = math.radians(pad.rotation)
    loops = pad.polygons or [
        [(sx * pad.width / 2, sy * pad.height / 2) for sx in (-1, 1) for sy in (-1, 1)]
    ]
    points = [
        (pad.x + x * math.cos(a) + y * math.sin(a), pad.y + y * math.cos(a) - x * math.sin(a))
        for loop in loops for x, y in loop
    ]  # fmt: skip
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _short(boxes: list[Box], edge: Box, margin: float, corner: float) -> bool:
    """Whether a rounded corner comes nearer than `margin` to something on the board."""
    r = min(corner, (edge[2] - edge[0]) / 2, (edge[3] - edge[1]) / 2)
    for bx, sx in ((0, 1), (2, -1)):
        for by, sy in ((1, 1), (3, -1)):
            cx, cy = edge[bx] + sx * r, edge[by] + sy * r
            for b in boxes:
                dx, dy = sx * (cx - b[bx]), sy * (cy - b[by])
                if dx > 0 and dy > 0 and math.hypot(dx, dy) > r - margin + 1e-6:
                    return True
    return False


def fit(
    plan: Plan, design: Design, facing: dict[str, str], room: float, keep: tuple[str, ...] = ()
) -> Design:
    """The board with its edge drawn `margin` around what is on it, and copper at least `room` away.

    No edge moves outwards. One that a sideways connector faces, or one named in `keep`, stays.
    """
    want = plan.outline
    loop = design.board.outline[0]
    xs, ys = zip(*loop, strict=True)
    now = most = (min(xs), min(ys), max(xs), max(ys))
    boxes = _hull(plan, design, facing, max(0.0, room - want.margin))
    held = {SIDES.index(s) for s in (*facing.values(), *keep)}
    edge = [
        now[k] if k in held
        else max(most[k], min(b[k] for b in boxes) - want.margin) if k < 2
        else min(most[k], max(b[k] for b in boxes) + want.margin)
        for k in range(4)
    ]  # fmt: skip
    corner = want.corner
    # Large corners need more room than the margin; what cannot grow gets a smaller radius.
    while corner > FINE and _short(boxes, tuple(edge), min(want.margin, corner), corner):
        wider = [
            e if k in held else max(most[k], e - 0.1) if k < 2 else min(most[k], e + 0.1)
            for k, e in enumerate(edge)
        ]
        if wider == edge:
            corner *= 0.8
        edge = wider
    edge = [round(e, 3) for e in edge]
    board = design.board.model_copy(update={"outline": [rounded(*edge, corner)]})
    return _moved(design.model_copy(update={"board": board}), -edge[0], -edge[1])


def _moved(design: Design, dx: float, dy: float) -> Design:
    """The board shifted, without its zones, which are drawn afterwards."""

    def at(item, *names: str):
        step = {"x": dx, "y": dy}
        return item.model_copy(
            update={n: round(getattr(item, n) + step[n[0]], 6) for n in names}
        )

    board = design.board
    changed = {
        "outline": [[(round(x + dx, 6), round(y + dy, 6)) for x, y in p] for p in board.outline],
        "pads": [at(p, "x", "y") for p in board.pads],
        "vias": [at(v, "x", "y") for v in board.vias],
        "tracks": [at(t, "x1", "y1", "x2", "y2") for t in board.tracks],
    }
    parts = [
        p.model_copy(update={"placement": at(p.placement, "x", "y")}) for p in design.parts
    ]
    return design.model_copy(
        update={"parts": parts, "board": board.model_copy(update=changed)}
    )


def with_edge(plan: Plan, outline: Outline) -> Plan:
    """The plan for this edge. A limit from the description holds only for `fit`."""
    if outline.shape == "fit":
        width, height = plan.limit or (0, 0)
        size = {"size_fixed": False, "size_limit": bool(plan.limit)}
    else:
        width, height = size_of(loop_of(outline))
        size = {"size_fixed": True, "size_limit": False}
    return plan.model_copy(update={"outline": outline, "width": width, "height": height, **size})


def told(outline: Outline) -> str:
    if outline.shape == "fit":
        return f"as small as the parts allow, with {outline.margin:g} mm around them"
    if outline.shape == "circle":
        return f"a circle of {outline.width:g} mm"
    width, height = size_of(loop_of(outline))
    return f"{'a polygon of ' if outline.shape == 'polygon' else ''}{width:g} x {height:g} mm"


def stated_edge(width: float, height: float, size_is: str, is_round: bool) -> Outline | None:
    """The edge that the description gives, or None if it leaves it open or gives a limit."""
    if not width or (size_is == "at most" and not is_round):
        return None
    if is_round:
        return Outline(shape="circle", width=width)
    return Outline(shape="rect", width=width, height=height, corner=min(1, width / 4, height / 4))


def edge_conflict(chosen: Outline, stated: Outline | None, limit: tuple | None) -> str:
    """What the description says against the chosen edge, or an empty string."""
    if stated and (chosen.shape != stated.shape or told(chosen) != told(stated)):
        return told(stated)
    if limit and chosen.shape != "fit":
        width, height = size_of(loop_of(chosen))
        if width > limit[0] + 0.05 or height > limit[1] + 0.05:
            return f"at most {limit[0]:g} x {limit[1]:g} mm"
    return ""


def depth(loop: list[Point], side: str, length: float) -> float:
    """How far from this side of the bounding box the board is `length` wide."""
    axis = 0 if side in ("left", "right") else 1
    flip = 1 if side in ("left", "top") else -1
    start = min(flip * p[axis] for p in loop)
    edges = list(zip(loop, [*loop[1:], loop[0]], strict=True))
    deepest = max(flip * p[axis] for p in loop) - start
    for step in range(int(deepest / 0.1)):
        d = step * 0.1 + 0.02
        at, cuts = flip * (start + d), []
        for a, b in edges:
            if (a[axis] > at) != (b[axis] > at):
                t = (at - a[axis]) / (b[axis] - a[axis])
                cuts.append(a[1 - axis] + t * (b[1 - axis] - a[1 - axis]))
        cuts.sort()
        if any(b - a >= length for a, b in zip(cuts[::2], cuts[1::2], strict=True)):
            return round(d, 2) if step else 0.0
    return 0.0


def corner_depth(loop: list[Point], corner: str) -> float:
    """How far from both sides of a corner of the bounding box the board begins."""
    xs, ys = zip(*loop, strict=True)
    x, sx = (min(xs), 1) if "left" in corner else (max(xs), -1)
    y, sy = (min(ys), 1) if "top" in corner else (max(ys), -1)
    for step in range(int(min(max(xs) - min(xs), max(ys) - min(ys)) / 0.1)):
        d = step * 0.1 + 0.05
        px, py, inside = x + sx * d, y + sy * d, False
        for (ax, ay), (bx, by) in zip(loop, [*loop[1:], loop[0]], strict=True):
            if (ay > py) != (by > py) and px < (bx - ax) * (py - ay) / (by - ay) + ax:
                inside = not inside
        if inside:
            return round(d, 2) if step else 0.0
    return 0.0


def centred(plan: Plan, design: Design, held: set[str], room: float) -> Design:
    """The placed parts moved together towards the middle of a board with a given edge.

    `held` names the sides that a placement rule ties a part to; the group does not move across
    them. Parts keep `room` to the edge, or what they had if that was less.
    """
    loop = design.board.outline[0]
    boxes = np.array([body(p, design.part(p.ref).placement) for p in plan.parts])
    points = np.array([
        (x, y) for x0, y0, x1, y1 in boxes
        for x in (x0, (x0 + x1) / 2, x1) for y in (y0, (y0 + y1) / 2, y1)
    ])  # fmt: skip
    # A corner of the board that points inwards can also lie inside a part.
    corners = np.array(loop)
    now = float(inwards(points[:, 0], points[:, 1], loop).min())
    room = min(room, now)
    low, high = np.array(loop).min(0), np.array(loop).max(0)
    first, last = boxes[:, :2].min(0), boxes[:, 2:].max(0)
    free = np.array([not held & {"left", "right"}, not held & {"top", "bottom"}])
    middle = ((low + high) - (first + last)) / 2 * free
    steps = [np.linspace(a, b, 25) if ok else np.zeros(1)
             for a, b, ok in zip(low - first, high - last, free, strict=True)]  # fmt: skip
    tries = [middle] if plan.outline.shape != "polygon" else []
    tries += [np.array((x, y)) for x in steps[0] for y in steps[1]]
    best, found = (round(min(now, 4), 0), -float(np.hypot(*middle))), np.zeros(2)
    for move in tries:
        at = points + move
        gap = float(inwards(at[:, 0], at[:, 1], loop).min())
        off = float(np.hypot(*(move - middle)))
        # A little less room is fine for a place nearer to the middle.
        rank = (round(min(gap, 4), 0), -off)
        inside = any(
            ((corners > b[:2] + move) & (corners < b[2:] + move)).all(1).any() for b in boxes
        )
        if gap >= room - 1e-6 and not inside and rank > best:
            best, found = rank, move
        if off == 0 and found is move:
            break
    if not found.any():
        return design
    dx, dy = (float(v) for v in found)
    parts = []
    for part in design.parts:
        at = part.placement
        moved = at.model_copy(update={"x": round(at.x + dx, 6), "y": round(at.y + dy, 6)})
        parts.append(part.model_copy(update={"placement": moved}))
    return design.model_copy(update={"parts": parts})


def inwards(x: np.ndarray, y: np.ndarray, loop: list[Point]) -> np.ndarray:
    """Distance to the board edge, negative outside."""
    gap, inside = np.full(x.shape, np.inf), np.zeros(x.shape, bool)
    for (ax, ay), (bx, by) in zip(loop, [*loop[1:], loop[0]], strict=True):
        dx, dy = bx - ax, by - ay
        size = dx * dx + dy * dy
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / size, 0, 1) if size else 0.0
        gap = np.minimum(gap, np.hypot(x - ax - t * dx, y - ay - t * dy))
        if ay != by:
            inside ^= ((ay > y) != (by > y)) & (x < dx * (y - ay) / dy + ax)
    return np.where(inside, gap, -gap)


def slide(design: Design, facing: dict[str, str], margin: float) -> Design:
    """A `fit` placement with room for the margin around it and sideways connectors at the edge."""
    xs, ys = zip(*design.board.outline[0], strict=True)
    x0, y0, x1, y1 = min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    step = {"left": (-margin, 0), "right": (margin, 0), "top": (0, -margin), "bottom": (0, margin)}
    parts = []
    for part in design.parts:
        dx, dy = step[facing[part.ref]] if part.ref in facing else (0, 0)
        at = part.placement
        moved = at.model_copy(update={"x": round(at.x + dx, 6), "y": round(at.y + dy, 6)})
        parts.append(part.model_copy(update={"placement": moved}))
    board = design.board.model_copy(update={"outline": [rounded(x0, y0, x1, y1, 0)]})
    return design.model_copy(update={"parts": parts, "board": board})


def nearest_pad(design: Design) -> float:
    """Distance from the edge of a rectangular board to its nearest pad."""
    xs, ys = zip(*design.board.outline[0], strict=True)
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    return min(
        (min(b[0] - x0, b[1] - y0, x1 - b[2], y1 - b[3]) for b in map(_pad, design.board.pads)),
        default=0.0,
    )
