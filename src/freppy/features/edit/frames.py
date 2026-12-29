from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from functools import cached_property

from ...machine.shapes import Shape, pad_cores
from ...models import Copper, Design, Label, Mark, Pad, Part, Placement
from .ops import Pose

Point = tuple[float, float]
Yard = Callable[[Part], list[Point] | None]
FLIP = {"F": "B", "B": "F", "top": "bottom", "bottom": "top"}
# KiCad counts courtyards that touch as overlapping.
TOUCH = 0.001


def other_side(layer: str) -> str:
    side, dot, rest = layer.partition(".")
    return f"{FLIP.get(side, side)}{dot}{rest}"


def _out(at: Placement, x: float, y: float) -> Point:
    """From the frame of a part to the board, as KiCad places it."""
    a, flip = math.radians(at.rotation), -1 if at.side == "bottom" else 1
    y *= flip
    return at.x + x * math.cos(a) + y * math.sin(a), at.y + y * math.cos(a) - x * math.sin(a)


def _in(at: Placement, x: float, y: float) -> Point:
    a, flip = math.radians(at.rotation), -1 if at.side == "bottom" else 1
    dx, dy = x - at.x, y - at.y
    return dx * math.cos(a) - dy * math.sin(a), flip * (dx * math.sin(a) + dy * math.cos(a))


@dataclass
class Frame:
    """One part in its own frame, taken from where the first board has it."""

    ref: str
    home: Placement
    pads: list[Pad]
    copper: list[Copper]
    label: Label | None
    courtyard: list[Point] = field(default_factory=list)
    known_yard: bool = False
    marks: list[Mark] = field(default_factory=list)

    @cached_property
    def local(self) -> list[Pad]:
        at, back = self.home, self.home.side == "bottom"
        found = []
        for pad in self.pads:
            x, y = _in(at, pad.x, pad.y)
            spin = pad.rotation - at.rotation
            found.append(pad.model_copy(
                update={"x": x, "y": y, "rotation": -spin if back else spin}
                | (_mirrored(pad) if back else {})
            ))  # fmt: skip
        return found

    @cached_property
    def body(self) -> list[list[Point]]:
        """What the part covers: its courtyard and every pad."""
        loops = [self.courtyard] if self.courtyard else []
        flat = Placement(x=0, y=0)
        for pad in self.local:
            for core, r in pad_cores(pad):
                x0, y0 = min(p[0] for p in core) - r, min(p[1] for p in core) - r
                x1, y1 = max(p[0] for p in core) + r, max(p[1] for p in core) + r
                loops.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        return loops or [[_out(flat, 0, 0)]]

    @cached_property
    def box(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*(p for loop in self.body for p in loop), strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def middle(self) -> Point:
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2, (y0 + y1) / 2

    def pads_at(self, at: Placement) -> list[Pad]:
        if at == self.home:
            return self.pads
        back = at.side == "bottom"
        found = []
        for pad in self.local:
            x, y = _out(at, pad.x, pad.y)
            spin = at.rotation - pad.rotation if back else at.rotation + pad.rotation
            found.append(pad.model_copy(
                update={"x": round(x, 6), "y": round(y, 6), "rotation": round(spin % 360, 6)}
                | (_mirrored(pad) if back else {})
            ))  # fmt: skip
        return found

    def copper_at(self, at: Placement) -> list[Copper]:
        if at == self.home:
            return self.copper
        turned = at.side != self.home.side
        return [
            c.model_copy(update={
                "polygon": [_rounded(_out(at, *_in(self.home, x, y))) for x, y in c.polygon],
                "layer": other_side(c.layer) if turned else c.layer,
            })
            for c in self.copper
        ]  # fmt: skip

    def label_at(self, at: Placement) -> Label | None:
        return self.label and self._moved(self.label, at)

    def marks_at(self, at: Placement) -> list[Mark]:
        return [self._moved(m, at) for m in self.marks]

    def _moved[T: Label](self, text: T, at: Placement) -> T:
        if at == self.home:
            return text
        x, y = _rounded(_out(at, *_in(self.home, text.x, text.y)))
        spin = text.rotation - self.home.rotation
        spin = at.rotation + (spin if at.side == self.home.side else -spin)
        return text.model_copy(update={"x": x, "y": y, "rotation": round(spin % 360, 6)})

    def loops_at(self, at: Placement) -> list[list[Point]]:
        return [[_out(at, *p) for p in loop] for loop in self.body]

    def box_at(self, at: Placement) -> tuple[float, float, float, float]:
        xs, ys = zip(*(p for loop in self.loops_at(at) for p in loop), strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    def yard_at(self, at: Placement) -> Shape | None:
        """The courtyard on its side of the board."""
        if len(self.courtyard) < 3 or not self.known_yard:
            return None
        points = tuple(_out(at, *p) for p in self.courtyard)
        return Shape("yard", None, points, TOUCH / 2, frozenset([at.side]), self.ref, at=(at.x, at.y))

    def turned(self, at: Placement, angle: float, about: Point | None = None) -> Placement:
        x, y = about or _out(at, *self.middle)
        a = math.radians(angle)
        dx, dy = at.x - x, at.y - y
        return Placement(
            x=round(x + dx * math.cos(a) + dy * math.sin(a), 6),
            y=round(y + dy * math.cos(a) - dx * math.sin(a), 6),
            rotation=round((at.rotation + angle) % 360, 6), side=at.side,
        )  # fmt: skip

    def flipped(self, at: Placement) -> Placement:
        """On the other side, with its middle where it was."""
        x, y = _out(at, *self.middle)
        new = at.model_copy(update={"side": FLIP[at.side]})
        nx, ny = _out(new, *self.middle)
        return new.model_copy(update={"x": round(at.x + x - nx, 6), "y": round(at.y + y - ny, 6)})


def _rounded(p: Point) -> Point:
    return round(p[0], 6), round(p[1], 6)


def _mirrored(pad: Pad) -> dict:
    return {
        "layers": [other_side(n) for n in pad.layers],
        "polygons": [[(x, -y) for x, y in loop] for loop in pad.polygons],
        "drill_offset": (pad.drill_offset[0], -pad.drill_offset[1]),
    }


def place_of(pose: Pose) -> Placement:
    return Placement(x=round(pose.x, 6), y=round(pose.y, 6), rotation=pose.rotation % 360,
                     side=pose.side)  # fmt: skip


def frames_of(design: Design, yard: Yard, refs: Collection[str] | None = None) -> dict[str, Frame]:
    """Frames of the parts that have a place. `yard` finds a courtyard in the frame of its part."""
    pads: dict[str, list[Pad]] = defaultdict(list)
    drawn: dict[str, list[Copper]] = defaultdict(list)
    for pad in design.board.pads:
        pads[pad.ref].append(pad)
    for c in design.board.copper:
        drawn[c.ref].append(c)
    found = {}
    for p in design.parts:
        if not p.placement or not p.ref or (refs is not None and p.ref not in refs):
            continue
        loop = yard(p)
        found[p.ref] = Frame(p.ref, p.placement, pads[p.ref], drawn[p.ref], p.label,
                             [tuple(q) for q in loop or []], loop is not None, p.marks)  # fmt: skip
    return found
