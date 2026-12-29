from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from ...models import Part
from .library import GRID, Drawing

Box = tuple[float, float, float, float]
Dir = tuple[int, int]

LEFT, RIGHT, UP, DOWN = (-1, 0), (1, 0), (0, -1), (0, 1)
# Advance of each letter in KiCad's stroke font, as a share of the text size.
_WIDTHS = {
    0.483: "!',.:;Iij", 0.531: "l", 0.579: "ft", 0.626: "r", 0.674: "()[]", 0.769: "*JT_vy°",
    0.722: "~", 0.817: "Lkxsz", 0.864: "?AFVYce", 0.912: "Eabdghnopqu", 0.96: "0123456789SXZ|",
    1.007: "#BCDGKPR", 1.055: "/HNOQUwµ", 1.15: "%MWΩ", 1.245: "&+-<=>±", 1.293: "@", 1.341: "m",
    0.8: " ",
}  # fmt: skip
_ADVANCE = {c: w for w, letters in _WIDTHS.items() for c in letters}


def text_width(text: str) -> float:
    """Width of KiCad's stroke font in text sizes, which are grid steps at 1.27 mm."""
    plain = text.replace("~{", "").replace("}", "")
    return sum(_ADVANCE.get(c, 1.0) for c in plain)


def turn(x: float, y: float, rotation: int, mirror: bool = False) -> tuple[float, float]:
    for _ in range(rotation // 90 % 4):
        x, y = y, -x
    return (-x if mirror else x), y


@dataclass(frozen=True)
class Text:
    """x, y is the middle of the text's left end, its centre or its right end."""

    text: str
    x: float
    y: float
    align: str = "left"

    @property
    def box(self) -> Box:
        wide = text_width(self.text)
        x0 = {"left": self.x, "center": self.x - wide / 2, "right": self.x - wide}[self.align]
        return (x0, self.y - 0.6, x0 + wide, self.y + 0.6)


@dataclass(frozen=True)
class Spot:
    number: str
    x: int
    y: int
    out: Dir
    name: str = ""
    etype: str = ""


@dataclass
class Placed:
    """One unit of a symbol. All lengths in grid steps of 1.27 mm."""

    drawing: Drawing
    unit: int
    part: Part | None = None
    net: str = ""
    x: int = 0
    y: int = 0
    rotation: int = 0
    mirror: bool = False
    texts: list[Text] = field(default_factory=list)

    def pins(self) -> list[Spot]:
        found = []
        for lead in self.drawing.units[self.unit].leads:
            x, y = turn(lead.x / GRID, lead.y / GRID, self.rotation, self.mirror)
            out = turn(*lead.out, self.rotation, self.mirror)
            found.append(Spot(lead.number, self.x + round(x), self.y + round(y),
                              (round(out[0]), round(out[1])), lead.name, lead.etype))  # fmt: skip
        return found

    def _turned(self, box: Box) -> Box:
        corners = [turn(box[i] / GRID, box[j] / GRID, self.rotation, self.mirror)
                   for i in (0, 2) for j in (1, 3)]  # fmt: skip
        xs, ys = [c[0] + self.x for c in corners], [c[1] + self.y for c in corners]
        return (min(xs), min(ys), max(xs), max(ys))

    def body(self) -> Box:
        return self._turned(self.drawing.units[self.unit].body)

    def stems(self) -> list[Box]:
        """The pin lines, without the last bit where a wire may join."""
        found = []
        for lead in self.drawing.units[self.unit].leads:
            if lead.hidden or lead.length <= 0:
                continue
            ax, ay = lead.x - lead.out[0] * 0.4, lead.y - lead.out[1] * 0.4
            bx, by = lead.x - lead.out[0] * lead.length, lead.y - lead.out[1] * lead.length
            found.append(self._turned((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))))
        return found

    def boxes(self) -> list[Box]:
        return [*self.solids(), *self.stems(), *self.numbers(), *(t.box for t in self.texts)]

    def numbers(self) -> list[Box]:
        """Where KiCad writes the pin numbers."""
        unit = self.drawing.units[self.unit]
        if not unit.numbers_shown or self.part is None:
            return []
        found = []
        for lead in unit.leads:
            if lead.hidden or lead.length < 1.5:
                continue
            at = turn(lead.x / GRID, lead.y / GRID, self.rotation, self.mirror)
            out = turn(*lead.out, self.rotation, self.mirror)
            far = lead.length / GRID / 2
            x, y = self.x + at[0] - out[0] * far, self.y + at[1] - out[1] * far
            half = text_width(lead.number) / 2
            if abs(out[0]) > 0.5:
                found.append((x - half, y - 1.2, x + half, y - 0.2))
            else:
                found.append((x - 1.2, y - half, x - 0.2, y + half))
        return found

    def solids(self) -> list[Box]:
        return [self._turned(b) for b in self.drawing.units[self.unit].solids]

    def moved(self, dx: int, dy: int) -> Placed:
        texts = [replace(t, x=t.x + dx, y=t.y + dy) for t in self.texts]
        return replace(self, x=self.x + dx, y=self.y + dy, texts=texts)


@dataclass(frozen=True)
class Wire:
    net: str
    x1: int
    y1: int
    x2: int
    y2: int

    def moved(self, dx: int, dy: int) -> Wire:
        return Wire(self.net, self.x1 + dx, self.y1 + dy, self.x2 + dx, self.y2 + dy)

    @property
    def box(self) -> Box:
        return (min(self.x1, self.x2), min(self.y1, self.y2),
                max(self.x1, self.x2), max(self.y1, self.y2))  # fmt: skip


@dataclass(frozen=True)
class Label:
    """`side` is where the text goes from the point; `wide` ones reach every block."""

    net: str
    x: int
    y: int
    side: Dir = RIGHT
    wide: bool = False
    shape: str = "passive"

    @property
    def box(self) -> Box:
        long = text_width(self.net) + (2.0 if self.wide else 0.2)
        dx, dy = self.side
        if self.wide:
            half = 0.95
            if dx:
                ends = sorted((self.x + dx * 0.2, self.x + dx * long))
                return (ends[0], self.y - half, ends[1], self.y + half)
            ends = sorted((self.y + dy * 0.2, self.y + dy * long))
            return (self.x - half, ends[0], self.x + half, ends[1])
        if dx:
            ends = sorted((self.x, self.x + dx * long))
            return (ends[0], self.y - 1.4, ends[1], self.y - 0.2)
        ends = sorted((self.y, self.y + dy * long))
        return (self.x - 1.4, ends[0], self.x - 0.2, ends[1])

    def moved(self, dx: int, dy: int) -> Label:
        return replace(self, x=self.x + dx, y=self.y + dy)


@dataclass(frozen=True)
class Port:
    net: str
    x: int
    y: int
    outs: tuple[Dir, ...]
    ref: str = ""

    def moved(self, dx: int, dy: int) -> Port:
        return replace(self, x=self.x + dx, y=self.y + dy)


@dataclass
class Group:
    """Symbols that keep their places to each other, with the wires between them."""

    symbols: list[Placed] = field(default_factory=list)
    wires: list[Wire] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    ports: list[Port] = field(default_factory=list)
    kind: str = ""

    def moved(self, dx: int, dy: int) -> Group:
        return Group(
            [s.moved(dx, dy) for s in self.symbols], [w.moved(dx, dy) for w in self.wires],
            [x.moved(dx, dy) for x in self.labels], [p.moved(dx, dy) for p in self.ports],
            self.kind,
        )  # fmt: skip

    def solids(self) -> list[Box]:
        return [b for s in self.symbols for b in s.boxes()] + [x.box for x in self.labels]

    def extent(self) -> Box:
        return union([*self.solids(), *(w.box for w in self.wires)])


def union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))  # fmt: skip


def overlap(a: Box, b: Box, room: float = 0.0) -> bool:
    return (a[0] < b[2] + room and b[0] < a[2] + room
            and a[1] < b[3] + room and b[1] < a[3] + room)  # fmt: skip


def snap(value: float) -> int:
    return math.ceil(value - 1e-6)
