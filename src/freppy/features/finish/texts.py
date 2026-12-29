from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

import numpy as np

from ...export.spans import Edits
from ...ingest.geometry import rotate
from ...machine.shapes import (
    Shape,
    close_pairs,
    inside_outline,
    outline_edges,
    pad_cores,
    pad_hole,
    segment_distance,
)
from ...models import Design
from .board import read
from .model import Text as Moved
from .raw import Raw, Text, read_raw

ROOM = 0.15
FAR = 4.0
STEP = 0.25
Box = tuple[float, float, float, float]


def _side(name: str) -> frozenset[str]:
    return frozenset([name])


def _box(shape: Shape) -> Box:
    return shape.box


def _apart(a: Box, b: Box) -> float:
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


class _Page:
    """Everything that a text must keep away from, on each side of the board."""

    def __init__(self, design: Design, raw: Raw) -> None:
        self.raw, self.edges = raw, outline_edges(design.board)
        self.pads, self.holes, self.lines, self.bodies = [], [], [], []
        both = frozenset("FB")
        for p in design.board.pads:
            sides = {
                s for s in "FB"
                if any(n in (f"{s}.Mask", "*.Mask", f"{s}.Cu", "*.Cu") for n in p.layers)
            }  # fmt: skip
            if p.drill:
                points, radius = pad_hole(p)
                self.holes.append(Shape("hole", None, points, radius, both, p.ref, p.number))
            if sides and min(p.width, p.height) > 0:
                self.pads += [
                    Shape("pad", None, points, radius, frozenset(sides), p.ref, p.number)
                    for points, radius in pad_cores(p)
                ]
        for v in design.board.vias:
            self.holes.append(Shape("via", None, ((v.x, v.y),), v.drill / 2, both))
        for one in raw.lines:
            if one.filled and len(one.points) > 2:
                self.lines.append(Shape("line", None, tuple(one.points), one.pen / 2, _side(one.side)))
                continue
            for a, b in zip(one.points, one.points[1:], strict=False):
                ends = (a, b) if a != b else (a,)
                self.lines.append(Shape("line", None, ends, one.pen / 2, _side(one.side)))
        yards = defaultdict(list)
        for ref, side, loop in raw.yards:
            yards[ref, side].append(loop)
        for (ref, side), loops in yards.items():
            self.bodies += [Shape("body", None, tuple(x), 0.0, _side(side), ref) for x in loops]
        for ref in raw.homes:
            if not any((ref, s) in yards for s in "FB"):
                own = [p for p in self.pads if p.ref == ref]
                self.bodies += [Shape("body", None, p.points, p.radius, p.layers, ref) for p in own]
        self.texts = {id(t): self.shape(t) for t in raw.texts}

    @staticmethod
    def shape(t: Text, slack: float = 0.0) -> Shape:
        return Shape("text", None, t.corners(slack), 0.0, _side(t.side), t.ref)

    def hits(self, one: Shape, others: list[Shape], room: float) -> bool:
        x0, y0, x1, y1 = one.box
        near = [
            s for s in others
            if s.layers & one.layers and s.box[0] < x1 + room and s.box[2] > x0 - room
            and s.box[1] < y1 + room and s.box[3] > y0 - room
        ]  # fmt: skip
        # Outlines that cross have the distance zero, which counts as a hit.
        room = max(room, 1e-6)
        return bool(near and close_pairs([one, *near], room, lambda a, b: a is one or b is one))

    def outside(self, one: Shape, room: float) -> bool:
        if not len(self.edges):
            return False
        xs, ys = zip(*one.points, strict=True)
        if not inside_outline(self.edges, xs, ys).all():
            return True
        ring = np.array([(*a, *b) for a, b in zip(one.points, one.points[1:] + one.points[:1], strict=True)])
        a = np.repeat(ring, len(self.edges), axis=0)
        return float(segment_distance(a, np.tile(self.edges, (len(ring), 1))).min()) < room

    def fault(self, t: Text) -> str | None:
        one = self.texts[id(t)]
        if self.hits(one, self.pads, 0):
            return "on a pad"
        if self.hits(one, self.holes, 0):
            return "on a hole"
        if self.outside(one, 0):
            return "over the board edge"
        if self.hits(one, [s for k, s in self.texts.items() if k != id(t)], 0):
            return "on another text"
        if 90 < t.shown % 360 < 270 or t.shown % 360 == 180:
            return "upside down"
        return None

    def spots(self, body: Box, w: float, h: float):
        """Middles of a text around a part, nearest and most central first."""
        x0, y0, x1, y1 = body
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        found = []
        for ring in range(int((FAR - ROOM) / STEP) + 1):
            away = ROOM + ring * STEP
            for up in (True, False):
                span = (x1 - x0 + w) / 2 if up else (y1 - y0 + h) / 2
                for k in range(-int(span / STEP), int(span / STEP) + 1):
                    slide = k * STEP
                    price = away + 0.3 * abs(slide) / max(span, STEP) + (0 if up else 0.05)
                    if up:
                        found += [(price, cx + slide, y0 - away - h / 2),
                                  (price + 0.01, cx + slide, y1 + away + h / 2)]  # fmt: skip
                    else:
                        found += [(price, x1 + away + w / 2, cy + slide),
                                  (price + 0.01, x0 - away - w / 2, cy + slide)]  # fmt: skip
        return [(x, y) for _, x, y in sorted(found)]

    def place(self, t: Text) -> tuple[float, float, float] | None:
        """A free spot for this text by its own part: anchor and angle."""
        side = _side(t.side)
        own = [s.box for s in self.bodies if s.ref == t.ref and s.layers & side]
        own = own or [s.box for s in self.pads if s.ref == t.ref]
        if not own:
            return None
        body = (min(b[0] for b in own), min(b[1] for b in own),
                max(b[2] for b in own), max(b[3] for b in own))  # fmt: skip
        reach = FAR + max(t.spread(0)) + 1
        others = [s for s in self.bodies if s.ref != t.ref and s.layers & side
                  and _apart(s.box, body) < reach]  # fmt: skip
        taken = [
            s
            for s in (*self.pads, *self.holes, *self.lines, *self.bodies,
                      *(x for k, x in self.texts.items() if k != id(t)))
            if s.layers & side and _apart(s.box, body) < reach
        ]  # fmt: skip
        now = t.shown % 180
        angles = [90.0, 0.0] if now == 90 else [0.0, 90.0]
        for clear in (0.3, 0.0, -math.inf):
            for angle in angles:
                w, h = t.spread(angle)
                for x, y in self.spots(body, w, h):
                    box = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
                    if any(_apart(box, s.box) < _apart(box, body) + clear for s in others):
                        continue
                    ring = ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))
                    one = Shape("text", None, ring, 0.0, side)
                    if self.hits(one, taken, 0.12) or self.outside(one, ROOM + 0.05):
                        continue
                    ax, ay = t.anchor((x, y), angle)
                    self.texts[id(t)] = one
                    return ax, ay, angle
        return None


def tidy(design: Design) -> tuple[str, list[Moved]]:
    """The board file with its bad reference texts moved, and what became of each of them."""
    text = read(Path(design.source))
    raw = read_raw(text)
    page, edits, found = _Page(design, raw), Edits(text), []
    bad = [(t, why) for t in raw.texts if t.reference and (why := page.fault(t))]
    # Where a text and another one collide, moving the first may free the second.
    crowd = {id(t): sum(_apart(s.box, page.texts[id(t)].box) < 2 for s in page.bodies) for t, _ in bad}
    for t, why in sorted(bad, key=lambda b: (b[1] == "on another text", -crowd[id(b[0])], b[0].ref)):
        if page.fault(t) is None:
            continue
        before = (round(t.x, 4), round(t.y, 4), t.angle)
        moved = Moved(ref=t.ref, why=why, before=before, size=t.size[1])
        found.append(moved)
        if t.locked:
            moved.why += ", but its part is locked"
            continue
        spot = page.place(t)
        if spot is None:
            continue
        moved.after = (round(spot[0], 4), round(spot[1], 4), spot[2])
        (hx, hy), turn = raw.homes[t.ref]
        x, y = rotate(spot[0] - hx, spot[1] - hy, -turn)
        at = next(i for i in t.item if isinstance(i, list) and i[0] == "at")
        # Words such as "unlocked" after the numbers stay.
        rest = "".join(f" {w}" for w in at[1:] if not _is_number(w))
        edits.replace((at.start, at.end), f"(at {_n(x)} {_n(y)} {_n(spot[2])}{rest})")
    return edits.apply(), found


def _is_number(word) -> bool:
    try:
        float(word)
    except ValueError:
        return False
    return True


def _n(value: float) -> str:
    return f"{round(value, 4) + 0.0:.4f}".rstrip("0").rstrip(".") or "0"
