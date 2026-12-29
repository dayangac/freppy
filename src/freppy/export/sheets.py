from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..ingest.kicad_files import sheet_tree
from .patch import read_text
from .sexpr import ExportError, node, nodes
from .source import version
from .spans import Edits, Span, item_id, parse_spans

Point = tuple[int, int]
LABELS = ("label", "global_label", "hierarchical_label")
# Marks that give a net a property; the pin must not be cut from them unseen.
MARKS = ("netclass_flag", "directive_label")
_UNIT = re.compile(r".*_(\d+)_(\d+)", re.DOTALL)
_SHAPES = ("polyline", "rectangle", "circle", "arc", "bezier")
Box = tuple[float, float, float, float]


def point(x: float, y: float) -> Point:
    """KiCad compares schematic positions exactly, in steps of 0.0001 mm."""
    return round(x * 10000), round(y * 10000)


def spot(item: list) -> Point:
    return point(*(float(v) for v in node(item, "at")[1:3]))


def value_of(item: list, name: str) -> str:
    found = next((p for p in nodes(item, "property") if p[1] == name), None)
    return str(found[2]) if found and len(found) > 2 else ""


def between(p: Point, a: Point, b: Point) -> bool:
    """Whether p lies on the segment, not on an end."""
    if p in (a, b):
        return False
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    # Half a step off the line still counts as on it.
    if abs(cross) > max(abs(b[0] - a[0]), abs(b[1] - a[1])):
        return False
    return (p[0] - a[0]) * (p[0] - b[0]) + (p[1] - a[1]) * (p[1] - b[1]) < 0


@dataclass
class Wire:
    item: Span
    ends: list[Point]


@dataclass
class Pin:
    symbol: Symbol
    number: str
    at: Point
    outward: tuple[int, int]
    hidden: bool


@dataclass
class Symbol:
    item: Span
    refs: list[str]
    power: bool
    pins: list[Pin] = field(default_factory=list)
    body: Box | None = None

    @property
    def ref(self) -> str:
        return self.refs[0]


def _turned(symbol: list):
    """The map from library coordinates, y up, to the sheet, y down: rotate, then mirror."""
    x, y, angle = ([float(v) for v in node(symbol, "at")[1:4]] + [0.0])[:3]
    c, s = round(math.cos(math.radians(angle))), round(math.sin(math.radians(angle)))
    flip = (node(symbol, "mirror") or ["", ""])[1]

    def move(px: float, py: float, origin: bool = True) -> tuple[float, float]:
        px, py = px * c - py * s, px * s + py * c
        if flip == "x":
            py = -py
        elif flip == "y":
            px = -px
        return (x + px, y - py) if origin else (px, -py)

    return move


def _corners(shape: list) -> Iterator[tuple[float, float]]:
    if shape[0] == "circle":
        x, y = (float(v) for v in node(shape, "center")[1:3])
        r = float(node(shape, "radius")[1])
        yield from ((x - r, y - r), (x + r, y + r))
        return
    for name in ("start", "mid", "end"):
        if found := node(shape, name):
            yield float(found[1]), float(found[2])
    for p in nodes(node(shape, "pts") or [], "xy"):
        yield float(p[1]), float(p[2])


def _bounds(points: list[tuple[float, float]]) -> Box | None:
    if not points:
        return None
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


class Sheet:
    """One schematic file with the places where its items connect."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.text = read_text(path)
        self.root = parse_spans(self.text)
        if self.root[0] != "kicad_sch":
            raise ExportError(f"{path.name} is not a KiCad schematic")
        self.version = version(self.root)
        self.edits = Edits(self.text)
        # Where it is used: the ids that lead to it, and the name that KiCad gives its nets.
        self.uses: list[tuple[str, str]] = []
        self.main = self
        self.gone: set[int] = set()

    def read(self) -> None:
        root = self.root
        self.wires = []
        for item in nodes(root, "wire"):
            ends = [point(float(p[1]), float(p[2])) for p in nodes(node(item, "pts"), "xy")]
            self.wires.append(Wire(item, ends))
        self.labels = [(x, spot(x)) for x in nodes(root, *LABELS)]
        self.marks = [spot(x) for x in nodes(root, *MARKS)]
        self.junctions = [(x, spot(x)) for x in nodes(root, "junction")]
        self.open = [(x, spot(x)) for x in nodes(root, "no_connect")]
        self.doors = [spot(p) for s in nodes(root, "sheet") for p in nodes(s, "pin")]
        for item in nodes(root, "bus_entry"):
            (x, y), (w, h) = ([float(v) for v in node(item, k)[1:3]] for k in ("at", "size"))
            self.doors += [point(x, y), point(x + w, y + h)]
        library = {str(s[1]): s for s in nodes(node(root, "lib_symbols") or [], "symbol")}
        self.symbols = [self._symbol(s, library) for s in nodes(root, "symbol")]

    def places(self, item: Span) -> list[tuple[Sheet, Span]]:
        """The entries that number a symbol, one per use, each with the file that holds it."""
        ways = [ids for ids, _ in self.uses]
        found = [
            (self, path)
            for project in nodes(node(item, "instances") or [], "project")
            for path in nodes(project, "path")
            if path[1] in ways
        ]
        # KiCad 6 keeps them all in the main sheet, without its id in front.
        old = nodes(node(self.main.root, "symbol_instances") or [], "path")
        mine = {f"/{f'{w}/{item_id(item)}'.split('/', 2)[2]}" for w in ways}
        return found or [(self.main, path) for path in old if path[1] in mine]

    def refs(self, item: Span) -> list[str]:
        """The references of a symbol; its own property may be outdated."""
        found = [str(node(path, "reference")[1]) for _, path in self.places(item)]
        return list(dict.fromkeys(found)) or [value_of(item, "Reference")]

    def _symbol(self, item: Span, library: dict[str, Span]) -> Symbol:
        name = str((node(item, "lib_name") or node(item, "lib_id"))[1])
        found = library.get(name)
        refs = self.refs(item)
        # Old libraries have power symbols without the mark; KiCad leaves "#" out of the netlist.
        power = refs[0].startswith("#") or (bool(found) and node(found, "power") is not None)
        made = Symbol(item, refs, power)
        if found is None:
            return made
        unit = str((node(item, "unit") or ["", "1"])[1])
        style = str((node(item, "convert") or node(item, "body_style") or ["", "1"])[1])
        move = _turned(item)
        drawn = []
        for part in nodes(found, "symbol"):
            m = _UNIT.fullmatch(str(part[1]))
            if not m or m[1] not in ("0", unit) or m[2] not in ("0", style):
                continue
            for shape in nodes(part, *_SHAPES):
                drawn += [move(*p) for p in _corners(shape)]
            for pin in nodes(part, "pin"):
                x, y, angle = ([float(v) for v in node(pin, "at")[1:4]] + [0.0])[:3]
                a = math.radians(angle)
                out = move(-round(math.cos(a)), -round(math.sin(a)), origin=False)
                hide = node(pin, "hide")
                hidden = "hide" in pin or (hide is not None and hide[1:2] != ["no"])
                at = point(*move(x, y))
                made.pins.append(Pin(made, str(node(pin, "number")[1]), at, out, hidden))
                length = float((node(pin, "length") or [0, 0])[1])
                drawn += [move(x, y), move(x + length * math.cos(a), y + length * math.sin(a))]
        made.body = _bounds(drawn)
        return made

    # What is left after the cuts so far

    def left(self, rows: list) -> list:
        return [r for r in rows if id(r[0]) not in self.gone]

    def live_wires(self) -> list[Wire]:
        return [w for w in self.wires if id(w.item) not in self.gone]

    def live_symbols(self) -> list[Symbol]:
        return [s for s in self.symbols if id(s.item) not in self.gone]

    def remove(self, item: Span) -> None:
        self.gone.add(id(item))
        self.edits.delete((item.start, item.end))

    def clusters(self) -> dict[Point, Point]:
        """For each point where something connects, one point that stands for its drawn net."""
        parent: dict[Point, Point] = {}

        def find(p: Point) -> Point:
            parent.setdefault(p, p)
            while parent[p] != p:
                parent[p] = parent[parent[p]]
                p = parent[p]
            return p

        joins = [p for _, p in self.left(self.labels) + self.left(self.junctions)] + self.marks
        for wire in self.live_wires():
            a, b = wire.ends
            parent[find(a)] = find(b)
            for p in joins:
                if between(p, a, b):
                    parent[find(p)] = find(b)
        for p in [*joins, *self.doors, *(x.at for s in self.live_symbols() for x in s.pins)]:
            find(p)
        return {p: find(p) for p in list(parent)}


def read_sheets(schematic: Path) -> dict[Path, Sheet]:
    """All sheets of a project, each with the places it is used in."""
    found = {path.resolve(): Sheet(path) for path in sheet_tree(schematic)}
    root = found[schematic.resolve()]

    def visit(sheet: Sheet, ids: str, name: str, above: tuple[Sheet, ...]) -> None:
        sheet.uses.append((ids, name))
        for item in nodes(sheet.root, "sheet"):
            file = value_of(item, "Sheetfile") or value_of(item, "Sheet file")
            path = (sheet.path.parent / file.replace("\\", "/")).resolve()
            below = found.get(path)
            if below and below not in above:
                title = value_of(item, "Sheetname") or value_of(item, "Sheet name")
                visit(below, f"{ids}/{item_id(item)}", f"{name}{title}/", (*above, sheet))

    visit(root, f"/{item_id(root.root)}", "/", ())
    for sheet in found.values():
        sheet.main = root
        sheet.read()
    return found
