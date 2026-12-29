from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable

import numpy as np

from ...models import Board, Pad, Part, Track
from .model import Box, Marks

# Shorter leftovers come from rounding, not from an edit.
SHORT = 0.002
ALIKE = 0.005
MAX_MARKS = 4000

Loop = list[tuple[float, float]]
Shift = tuple[float, float]


def step(value: float) -> int:
    """Tenths of a micrometre. The offset keeps KiCad's nanometre grid off the rounding edges."""
    return round((value + 3.7e-6) * 1e4)


def box_of(marks: Iterable[Marks]) -> Box | None:
    xs, ys = [], []
    for mark in marks:
        for x1, y1, x2, y2, _ in mark.segments:
            xs += [x1, x2]
            ys += [y1, y2]
        for x, y, d in mark.discs:
            xs += [x - d / 2, x + d / 2]
            ys += [y - d / 2, y + d / 2]
        for loop in mark.polygons:
            xs += [p[0] for p in loop]
            ys += [p[1] for p in loop]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def hug(*boxes: Box | None) -> Box | None:
    known = [b for b in boxes if b]
    if not known:
        return None
    return (
        min(b[0] for b in known),
        min(b[1] for b in known),
        max(b[2] for b in known),
        max(b[3] for b in known),
    )


def moved_loop(loop: Loop, shift: Shift) -> Loop:
    return [(x + shift[0], y + shift[1]) for x, y in loop] if any(shift) else loop


def moved_board(board: Board, shift: Shift) -> Board:
    if not any(shift):
        return board
    dx, dy = shift

    def at(item):
        return item.model_copy(update={"x": item.x + dx, "y": item.y + dy})

    def line(t: Track) -> Track:
        ends = {"x1": t.x1 + dx, "y1": t.y1 + dy, "x2": t.x2 + dx, "y2": t.y2 + dy}
        return t.model_copy(update=ends)

    def area(item):
        return item.model_copy(update={"polygon": moved_loop(item.polygon, shift)})

    return board.model_copy(
        update={
            "outline": [moved_loop(loop, shift) for loop in board.outline],
            "pads": [at(p) for p in board.pads],
            "tracks": [line(t) for t in board.tracks],
            "vias": [at(v) for v in board.vias],
            "zones": [area(z) for z in board.zones],
            "copper": [area(c) for c in board.copper],
        }
    )


def pad_loop(pad: Pad) -> list[Loop]:
    a = math.radians(pad.rotation)
    cos, sin = math.cos(a), math.sin(a)
    w, h = pad.width / 2, pad.height / 2
    loops = pad.polygons or [[(-w, -h), (w, -h), (w, h), (-w, h)]]
    return [
        [(pad.x + x * cos + y * sin, pad.y - x * sin + y * cos) for x, y in loop] for loop in loops
    ]


def part_marks(board: Board) -> dict[str, Marks]:
    """The pads of every part, as outlines."""
    found: dict[str, Marks] = defaultdict(Marks)
    for pad in board.pads:
        found[pad.ref].polygons.extend(pad_loop(pad))
    return found


def _local(pad: Pad, part: Part) -> tuple[float, float, float]:
    p = part.placement
    a = math.radians(p.rotation)
    dx, dy = pad.x - p.x, pad.y - p.y
    x = dx * math.cos(a) - dy * math.sin(a)
    y = dx * math.sin(a) + dy * math.cos(a)
    return x, y, (pad.rotation - p.rotation) % 360


def _turn_apart(a: float, b: float, every: float) -> float:
    d = abs(a - b) % every
    return min(d, every - d)


def _same_pad(a: tuple[Pad, Part, set[str]], b: tuple[Pad, Part, set[str]]) -> bool:
    (p, part_p, on_p), (q, part_q, on_q) = a, b
    x, y, turn = _local(p, part_p)
    u, v, other = _local(q, part_q)
    if p.number != q.number or p.shape != q.shape or p.plated != q.plated or on_p != on_q:
        return False
    if len(p.polygons) != len(q.polygons):
        return False
    round_pad = p.shape == "circle" and not p.polygons and not p.drill_height
    if not round_pad and _turn_apart(turn, other, 360 if p.polygons else 180) > 0.02:
        return False
    sizes = [(x, u), (y, v), (p.width, q.width), (p.height, q.height), (p.corner, q.corner)]
    sizes += [(p.drill or 0, q.drill or 0), (p.drill_height or 0, q.drill_height or 0)]
    sizes += list(zip(p.drill_offset, q.drill_offset, strict=True))
    if any(abs(s - t) > ALIKE for s, t in sizes):
        return False
    return all(alike(m, n) for m, n in zip(p.polygons, q.polygons, strict=True))


def pads_differ(old: list[Pad], a: Part, new: list[Pad], b: Part, layers: set[str]) -> bool:
    """Whether the footprint itself has other pads, wherever the part sits."""
    if not a.placement or not b.placement or a.placement.side != b.placement.side:
        return False

    def ready(pads: list[Pad], part: Part) -> list:
        # Files may name copper layers that this board does not have.
        return [(p, part, {n for n in p.layers if n in layers or ".Cu" not in n}) for p in pads]

    if len(old) != len(new):
        return True
    free = ready(new, b)
    for pad in ready(old, a):
        twin = next((other for other in free if _same_pad(pad, other)), None)
        if twin is None:
            return True
        free.remove(twin)
    return False


def _outside(a: Loop, b: Loop) -> float:
    """How far a corner of `a` lies from the line of `b`."""
    points = np.asarray(a, float)[:, None, :]
    start = np.asarray(b, float)
    way = np.roll(start, -1, 0) - start
    length = (way**2).sum(1)
    t = ((points - start) * way).sum(2) / np.where(length > 0, length, 1)
    nearest = start + np.clip(t, 0, 1)[..., None] * way
    return float(np.sqrt(((points - nearest) ** 2).sum(2).min(1).max()))


def alike(a: Loop, b: Loop, within: float = ALIKE) -> bool:
    """The same closed line, whatever its first corner, direction and spare corners."""
    if not a or not b:
        return not a and not b
    if len(a) == len(b) and all(
        abs(p[0] - q[0]) <= within and abs(p[1] - q[1]) <= within for p, q in zip(a, b, strict=True)
    ):
        return True
    ends = [
        abs(f(p[i] for p in a) - f(p[i] for p in b)) for f in (min, max) for i in (0, 1)
    ]  # fmt: skip
    return max(ends) <= within and _outside(a, b) <= within and _outside(b, a) <= within


def without_twins(old: list[Loop], new: list[Loop]) -> tuple[list[Loop], list[Loop]]:
    free, gone = list(new), []
    for loop in old:
        twin = next((i for i, other in enumerate(free) if alike(loop, other)), None)
        if twin is None:
            gone.append(loop)
        else:
            free.pop(twin)
    return gone, free


def line_key(t: Track) -> tuple:
    return t.layer, tuple(sorted([(step(t.x1), step(t.y1)), (step(t.x2), step(t.y2))]))


def uncovered(tracks: list[Track], others: list[Track]) -> list[Track]:
    """The stretches of `tracks` that no track of the same width in `others` runs along."""
    counts = Counter((t.net, step(t.width), line_key(t)) for t in others)
    rest = []
    for t in tracks:
        key = t.net, step(t.width), line_key(t)
        if counts[key]:
            counts[key] -= 1
        else:
            rest.append(t)
    if not rest:
        return []
    groups: dict[tuple, list[Track]] = defaultdict(list)
    for t in others:
        groups[t.net, step(t.width), t.layer].append(t)
    ends = {
        key: np.array([(t.x1, t.y1, t.x2, t.y2) for t in found]) for key, found in groups.items()
    }
    out = []
    for t in rest:
        out += _cut(t, ends.get((t.net, step(t.width), t.layer)))
    return out


def _cut(t: Track, others: np.ndarray | None) -> list[Track]:
    length = math.hypot(t.x2 - t.x1, t.y2 - t.y1)
    if length < SHORT:
        return []
    if others is None:
        return [t]
    ux, uy = (t.x2 - t.x1) / length, (t.y2 - t.y1) / length
    dx, dy = others[:, 0::2] - t.x1, others[:, 1::2] - t.y1
    along, beside = dx * ux + dy * uy, dx * uy - dy * ux
    on = (np.abs(beside) <= SHORT / 2).all(1)
    covered = sorted((min(a), max(a)) for a in along[on].tolist())
    left, at = [], 0.0
    for start, end in [*covered, (length, length)]:
        if start - at > SHORT:
            left.append((at, min(start, length)))
        at = max(at, end)
        if at >= length:
            break
    return [
        t.model_copy(
            update={
                "x1": t.x1 + ux * a, "y1": t.y1 + uy * a, "x2": t.x1 + ux * b, "y2": t.y1 + uy * b,
            }
        )
        for a, b in left
    ]  # fmt: skip


def length_of(tracks: Iterable[Track]) -> float:
    return sum(math.hypot(t.x2 - t.x1, t.y2 - t.y1) for t in tracks)


def track_marks(tracks: Iterable[Track]) -> list[Marks]:
    by_layer: dict[str, Marks] = {}
    for t in tracks:
        mark = by_layer.setdefault(t.layer, Marks(layer=t.layer))
        if len(mark.segments) < MAX_MARKS:
            mark.segments.append((t.x1, t.y1, t.x2, t.y2, t.width))
    return list(by_layer.values())
