from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from ...author.gaps import read_gaps
from ...export.sexpr import node, nodes
from ...export.spans import Span, parse_spans
from ...ingest.geometry import arc, circle, join_paths, place, rotate

Point = tuple[float, float]
SIDES = ("F", "B")
_KINDS = ("line", "arc", "rect", "circle", "poly", "curve")
# Advance of the letters of KiCad's own font, as a share of the text size.
_WIDE = {"I": 0.5, "J": 0.8, "M": 1.15, "W": 1.15, "1": 0.95, ".": 0.5, "-": 1.2, "_": 0.8}


@dataclass
class Text:
    """A text on the silkscreen. `x, y` is its anchor on the board."""

    ref: str
    words: str
    side: str
    x: float
    y: float
    angle: float
    size: tuple[float, float]
    pen: float
    justify: frozenset[str]
    upright: bool
    reference: bool
    item: Span
    locked: bool = False

    @property
    def shown(self) -> float:
        """The angle as KiCad draws it."""
        turn = self.angle % 360
        if self.upright:
            while turn > 90:
                turn -= 180
        return turn

    def corners(self, slack: float = 0.0) -> tuple[Point, ...]:
        """The box around the letters, grown by `slack`."""
        x0, y0, x1, y1 = self._local()
        ring = [(x0 - slack, y0 - slack), (x1 + slack, y0 - slack),
                (x1 + slack, y1 + slack), (x0 - slack, y1 + slack)]  # fmt: skip
        return tuple(place(x, y, (self.x, self.y), self.shown) for x, y in ring)

    def _local(self) -> tuple[float, float, float, float]:
        lines = self.words.split("\n")
        wide, high = self.size
        w = max(sum(_WIDE.get(c, 1.0) for c in line) for line in lines) * wide - 0.15 * wide
        w, h = max(w, 0.1) + self.pen, high * (1 + 1.6 * (len(lines) - 1)) + self.pen
        x0 = 0 if "left" in self.justify else -w if "right" in self.justify else -w / 2
        y0 = 0 if "top" in self.justify else -h if "bottom" in self.justify else -h / 2
        if "mirror" in self.justify:
            x0 = -x0 - w
        return x0, y0, x0 + w, y0 + h

    def anchor(self, middle: Point, angle: float) -> Point:
        """Where the anchor goes so that the box has its middle there."""
        x0, y0, x1, y1 = self._local()
        dx, dy = rotate((x0 + x1) / 2, (y0 + y1) / 2, angle)
        return middle[0] - dx, middle[1] - dy

    def spread(self, angle: float) -> tuple[float, float]:
        x0, y0, x1, y1 = self._local()
        w, h = x1 - x0, y1 - y0
        return (h, w) if angle % 180 else (w, h)


@dataclass
class Line:
    side: str
    points: list[Point]
    pen: float
    filled: bool = False


@dataclass
class Raw:
    """What a board file holds beyond the shared model."""

    texts: list[Text] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    yards: list[tuple[str, str, list[Point]]] = field(default_factory=list)
    no_vias: list[tuple[frozenset[str], list[Point]]] = field(default_factory=list)
    homes: dict[str, tuple[Point, float]] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    own_gaps: dict[tuple[str, str], float] = field(default_factory=dict)


def _floats(item: list | None, count: int) -> list[float]:
    found = []
    for x in (item or [])[1:]:
        if isinstance(x, str) and re.fullmatch(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", x):
            found.append(float(x))
    return (found + [0.0] * count)[:count]


def _path(item: list, kind: str) -> tuple[list[Point], bool]:
    def at(name: str) -> Point:
        x, y = _floats(node(item, name), 2)
        return x, y

    if kind == "line":
        return [at("start"), at("end")], False
    if kind == "arc":
        return arc(at("start"), at("mid"), at("end")), False
    if kind == "rect":
        (x1, y1), (x2, y2) = at("start"), at("end")
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)], True
    if kind == "circle":
        return circle(at("center"), math.dist(at("center"), at("end"))), True
    rows = [tuple(_floats(p, 2)) for p in nodes(node(item, "pts") or [], "xy")]
    return rows, kind == "poly"


def _layers(item: list) -> list[str]:
    return [str(v) for x in nodes(item, "layer", "layers") for v in x[1:]]


def _yes(item: list, name: str) -> bool:
    found = node(item, name)
    return found[1:2] != ["no"] if found else name in item[1:]


def _hidden(item: list) -> bool:
    effects = node(item, "effects") or []
    return _yes(item, "hide") or _yes(effects, "hide")


def _pen(item: list) -> float:
    width = node(item, "width") or node(node(item, "stroke") or [], "width")
    return _floats(width, 1)[0]


def _drawn(owner: list, prefix: str) -> Iterator[tuple[list, str]]:
    for kind in _KINDS:
        for item in nodes(owner, f"{prefix}_{kind}"):
            yield item, kind


class _Reader:
    def __init__(self, text: str) -> None:
        self.text, self.raw = text, Raw()
        self.root = root = parse_spans(text)
        self.copper = [
            str(x[1]) for x in node(root, "layers") or []
            if isinstance(x, list) and len(x) > 1 and str(x[1]).endswith(".Cu")
        ]  # fmt: skip

    def read(self) -> Raw:
        seen: set[str] = set()
        for item in nodes(self.root, "footprint", "module"):
            name = self._name(item) or "unnamed"
            ref, n = name, 1
            # The same way of telling twins apart as the board reader has.
            while ref in seen:
                n += 1
                ref = f"{name}_{n}"
            seen.add(ref)
            self._footprint(item, ref)
        self._owner(self.root, "gr", "", (0.0, 0.0), 0.0)
        return self.raw

    @staticmethod
    def _name(item: list) -> str:
        for x in nodes(item, "property"):
            if x[1:2] == ["Reference"] and len(x) > 2:
                return str(x[2])
        for x in nodes(item, "fp_text"):
            if x[1:2] == ["reference"] and len(x) > 2:
                return str(x[2])
        return ""

    def _footprint(self, item: Span, ref: str) -> None:
        x, y, angle = _floats(node(item, "at"), 3)
        self.raw.homes[ref] = (x, y), angle
        body = self.text[item.start : item.end]
        if "(clearance " in body:
            self.raw.own_gaps |= {(ref, pin): gap for pin, gap in read_gaps(body).items()}
        self._owner(item, "fp", ref, (x, y), angle)
        locked = _yes(item, "locked")
        for field_ in nodes(item, "property"):
            if len(field_) > 2 and node(field_, "layer"):
                self._text(field_, ref, str(field_[2]), field_[1] == "Reference", (x, y), angle, locked)
        for side in SIDES:
            paths, loops = [], []
            for shape, kind in _drawn(item, "fp"):
                if f"{side}.CrtYd" in _layers(shape):
                    points, closed = _path(shape, kind)
                    (loops if closed else paths).append(points)
            loops += [p for p in join_paths(paths) if len(p) > 2]
            self.raw.yards += [
                (ref, side, [place(px, py, (x, y), angle) for px, py in loop]) for loop in loops
            ]

    def _owner(self, owner: list, prefix: str, ref: str, origin: Point, angle: float) -> None:
        for shape, kind in _drawn(owner, prefix):
            for side in SIDES:
                if f"{side}.SilkS" in _layers(shape):
                    points, closed = _path(shape, kind)
                    if not points:
                        continue
                    fill = node(shape, "fill")
                    solid = bool(fill) and fill[1:2] in (["solid"], ["yes"])
                    points = [place(px, py, origin, angle) for px, py in points]
                    if closed and not solid:
                        points.append(points[0])
                    self.raw.lines.append(Line(side, points, _pen(shape), solid))
        for item in nodes(owner, f"{prefix}_text"):
            words = item[2] if prefix == "fp" else item[1]
            own = prefix == "fp" and item[1] == "reference"
            self._text(item, ref, str(words), own, origin, angle, False)
        for zone in nodes(owner, "zone"):
            area = node(zone, "keepout")
            if not area or (node(area, "vias") or [""])[-1] != "not_allowed":
                continue
            on = {n for name in _layers(zone) for n in self._expand(name)}
            for ring in nodes(zone, "polygon"):
                points = [tuple(_floats(p, 2)) for p in nodes(node(ring, "pts") or [], "xy")]
                if len(points) > 2:
                    self.raw.no_vias.append((frozenset(on), points))

    def _expand(self, name: str) -> list[str]:
        if name == "*.Cu":
            return self.copper
        return ["F.Cu", "B.Cu"] if name == "F&B.Cu" else [name] if name.endswith(".Cu") else []

    def _text(
        self, item: Span, ref: str, words: str, own: bool, origin: Point, angle: float, locked: bool
    ) -> None:
        side = next((s for s in SIDES if f"{s}.SilkS" in _layers(item)), None)
        if side is None or _hidden(item) or not words.strip():
            return
        effects = node(item, "effects") or []
        font = node(effects, "font") or []
        high, wide = _floats(node(font, "size"), 2)
        at = node(item, "at") or []
        x, y, turn = _floats(at, 3)
        self.raw.texts.append(
            Text(
                ref=ref,
                words=words.replace("${REFERENCE}", ref),
                side=side,
                x=(spot := place(x, y, origin, angle))[0],
                y=spot[1],
                angle=turn,
                size=(wide or 1.0, high or 1.0),
                pen=_floats(node(font, "thickness"), 1)[0] or 0.15 * (high or 1.0),
                justify=frozenset(str(x) for x in (node(effects, "justify") or [])[1:]),
                upright=bool(ref) and not ("unlocked" in at[1:] or _yes(item, "unlocked")),
                reference=own,
                item=item,
                locked=locked,
            )
        )


def read_raw(text: str) -> Raw:
    return _Reader(text).read()
