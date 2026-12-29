from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from ...checks.names import is_ground
from ...export.sexpr import node, nodes, parse
from .library import GRID, Unit, _is_hidden, read_units
from .shapes import Box, text_width, turn

Point = tuple[float, float]
MEANING = {
    "overlaps": "symbols, texts and labels that lie on each other",
    "wires_over": "wires that run through a symbol or a text",
    "crossings": "wires that cross without joining",
    "off_grid": "pins that are not on the 1.27 mm grid",
    "upright": "share of supply symbols that point up and grounds that point down",
    "flow": "share of wired outputs that stand left of the input they drive",
    "wired": "share of signal connections drawn as a wire instead of by name",
    "corners": "corners per wired connection",
}


@dataclass
class Numbers:
    """How readable a sheet is. None means that the sheet has nothing to count."""

    parts: int = 0
    overlaps: int = 0
    wires_over: int = 0
    crossings: int = 0
    off_grid: int = 0
    upright: float | None = None
    flow: float | None = None
    wired: float | None = None
    corners: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class _Pin:
    at: Point
    etype: str
    ref: str
    number: str


@dataclass
class _Item:
    kind: str
    owner: str
    box: Box


def _around(points: list[Point]) -> Box:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _round(p: Point) -> Point:
    return round(p[0], 3), round(p[1], 3)


def _text_box(text: str, item: list, turned: int = 0, mirror: bool = False) -> Box:
    at = node(item, "at")
    x, y = float(at[1]), float(at[2])
    angle = int(float(at[3])) % 360 if len(at) > 3 else 0
    effects = node(item, "effects") or []
    font = node(effects, "font") or []
    size = float((node(font, "size") or [0, GRID])[1])
    justify = node(effects, "justify") or []
    long, high = text_width(text) * size, size
    x0 = 0.0 if "left" in justify else -long if "right" in justify else -long / 2
    y0 = -high if "bottom" in justify else 0.0 if "top" in justify else -high / 2
    ends = [turn(a, b, angle % 180) for a in (x0, x0 + long) for b in (y0, y0 + high)]
    ends = [turn(a, b, turned, mirror) for a, b in ends]
    return _around([(x + a, y + b) for a, b in ends])


def _label_box(item: list) -> Box:
    at = node(item, "at")
    x, y, angle = float(at[1]), float(at[2]), int(float(at[3])) % 360
    size = float((node(node(node(item, "effects"), "font"), "size") or [0, GRID])[1])
    long = text_width(str(item[1])) * size
    if item[0] == "label":
        box = (0.0, -size * 1.36, long, -size * 0.2)
    else:
        box = (size * 0.2, -size * 0.95, long + size * 1.6, size * 0.95)
    if angle == 180 and item[0] == "label":
        ends = [(-long, box[1]), (0.0, box[3])]
    else:
        ends = [turn(a, b, angle) for a in (box[0], box[2]) for b in (box[1], box[3])]
    return _around([(x + a, y + b) for a, b in ends])


def _hit(a: Box, b: Box, room: float = -0.15) -> bool:
    return (a[0] < b[2] + room and b[0] < a[2] + room
            and a[1] < b[3] + room and b[1] < a[3] + room)  # fmt: skip


class SheetReader:
    def __init__(self, path: Path, instance: str | None = None) -> None:
        self.instance = instance
        tree = parse(path.read_text(encoding="utf-8", errors="replace"))
        library = {s[1]: s for s in nodes(node(tree, "lib_symbols") or [], "symbol")}
        self.units: dict[str, dict[int, Unit]] = {}
        self.pins: list[_Pin] = []
        self.items: list[_Item] = []
        self.power: list[tuple[str, Point, Box]] = []
        self.wires: list[tuple[Point, Point]] = []
        self.names: list[tuple[Point, str]] = []
        self.labels: list[tuple[Point, str, Box]] = []
        self.dots = {_round((float(p[1]), float(p[2]))) for j in nodes(tree, "junction")
                     for p in [node(j, "at")]}  # fmt: skip
        self.parts: set[str] = set()
        for item in nodes(tree, "symbol"):
            name = str((node(item, "lib_name") or node(item, "lib_id"))[1])
            if name in library:
                self._symbol(item, name, library[name])
        for item in nodes(tree, "wire"):
            a, b = [(float(p[1]), float(p[2])) for p in nodes(node(item, "pts"), "xy")][:2]
            self.wires.append((_round(a), _round(b)))
        for item in nodes(tree, "label", "global_label", "hierarchical_label"):
            at = node(item, "at")
            self.names.append((_round((float(at[1]), float(at[2]))), str(item[1])))
            self.items.append(_Item("label", f"label {len(self.items)}", _label_box(item)))
            self.labels.append((self.names[-1][0], str(item[1]), self.items[-1].box))

    def _symbol(self, item: list, name: str, tree: list) -> None:
        units = self.units.get(name)
        if units is None:
            units = self.units[name] = read_units(tree)
        number = int((node(item, "unit") or [0, 1])[1])
        unit = units.get(number) or next(iter(units.values()))
        at = node(item, "at")
        x, y, rotation = float(at[1]), float(at[2]), int(float(at[3])) % 360
        flip = node(item, "mirror")
        flips = [str(v) for v in flip[1:]] if flip else []

        def place(px: float, py: float) -> Point:
            px, py = turn(px, py, rotation)
            return x + (-px if "y" in flips else px), y + (-py if "x" in flips else py)

        fields = {str(p[1]): p for p in nodes(item, "property")}
        ref = self._reference(item) or (
            str(fields["Reference"][2]) if "Reference" in fields else ""
        )
        owner = f"{ref} {number}"
        if node(tree, "power"):
            value = str(fields["Value"][2]) if "Value" in fields else name
            for lead in unit.leads:
                spot = _round(place(lead.x, lead.y))
                body = _around([place(unit.body[i], unit.body[j]) for i in (0, 2) for j in (1, 3)])
                if "PWR_FLAG" not in name:
                    self.power.append((value, spot, body))
                    self.names.append((spot, value))
        else:
            self.parts.add(ref)
            for lead in unit.leads:
                self.pins.append(_Pin(_round(place(lead.x, lead.y)), lead.etype, ref, lead.number))
        for box in unit.solids:
            ends = [place(box[i], box[j]) for i in (0, 2) for j in (1, 3)]
            self.items.append(_Item("symbol", owner, _around(ends)))
        for key, prop in fields.items():
            shown = str(prop[2])
            if _is_hidden(node(prop, "effects") or []) or _is_hidden(prop) or not shown.strip():
                continue
            if key == "Reference" and len(units) > 1:
                shown += "A"
            self.items.append(
                _Item("text", owner, _text_box(shown, prop, rotation, "y" in flips))
            )  # fmt: skip

    def _reference(self, item: list) -> str | None:
        """A sheet that is used twice holds the names of both uses."""
        if self.instance is None:
            return None
        for project in nodes(node(item, "instances") or [], "project"):
            for path in nodes(project, "path"):
                if path[1] == self.instance and (ref := node(path, "reference")):
                    return str(ref[1])
        return None


def joins(sheet: SheetReader) -> dict[Point, Point]:
    parent: dict[Point, Point] = {}

    def find(p: Point) -> Point:
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    for a, b in sheet.wires:
        parent[find(a)] = find(b)
    spots = {p.at for p in sheet.pins} | {p for p, _ in sheet.names} | sheet.dots
    spots |= {e for w in sheet.wires for e in w}
    for p in spots:
        for a, b in sheet.wires:
            if p not in (a, b) and _inside(p, a, b):
                parent[find(p)] = find(a)
    return {p: find(p) for p in spots}


def _inside(p: Point, a: Point, b: Point) -> bool:
    if abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) > 1e-3:
        return False
    return (min(a[0], b[0]) - 1e-6 <= p[0] <= max(a[0], b[0]) + 1e-6
            and min(a[1], b[1]) - 1e-6 <= p[1] <= max(a[1], b[1]) + 1e-6)  # fmt: skip


def measure(path: Path) -> Numbers:
    """Counts from the file alone, so that it can judge a sheet that somebody else drew."""
    sheet = SheetReader(Path(path))
    made = Numbers(parts=len(sheet.parts))
    for i, a in enumerate(sheet.items):
        for b in sheet.items[i + 1 :]:
            if a.owner != b.owner and _hit(a.box, b.box):
                made.overlaps += 1
    ends = {p.at for p in sheet.pins}
    for a, b in sheet.wires:
        line = _around([a, b])
        for item in sheet.items:
            if item.kind != "label" and _hit(line, item.box, -0.1):
                made.wires_over += 1
    level = [w for w in sheet.wires if w[0][1] == w[1][1]]
    upright = [w for w in sheet.wires if w[0][0] == w[1][0]]
    for a, b in level:
        for c, d in upright:
            p = (c[0], a[1])
            if (min(a[0], b[0]) < p[0] < max(a[0], b[0]) and min(c[1], d[1]) < p[1] < max(c[1], d[1])
                    and p not in sheet.dots):  # fmt: skip
                made.crossings += 1
    made.off_grid = sum(
        any(abs(v / GRID - round(v / GRID)) > 1e-2 for v in p.at) for p in sheet.pins
    )
    right = [
        (body[1] + body[3]) / 2 > spot[1] if is_ground(name) or name.startswith("-")
        else (body[1] + body[3]) / 2 < spot[1] for name, spot, body in sheet.power
    ]  # fmt: skip
    made.upright = round(sum(right) / len(right), 3) if right else None
    _connections(sheet, made, ends)
    return made


def _connections(sheet: SheetReader, made: Numbers, ends: set[Point]) -> None:
    piece = joins(sheet)
    for spot in ends:
        piece.setdefault(spot, spot)
    rails = {name for name, _, _ in sheet.power}
    names = {piece.get(p, p): n for p, n in sheet.names}
    pins: dict[Point, list[_Pin]] = defaultdict(list)
    for pin in sheet.pins:
        pins[piece[pin.at]].append(pin)
    nets: dict[object, list[Point]] = defaultdict(list)
    for root in pins:
        name = names.get(root)
        if name not in rails:
            nets[name if name is not None else root].append(root)
    needed = drawn = 0
    good = total = 0
    for roots in nets.values():
        spots = [len({p.at for p in pins[r]}) for r in roots]
        needed += sum(spots) - 1
        drawn += sum(s - 1 for s in spots)
        for root in roots:
            outs = [p for p in pins[root] if p.etype in ("output", "power_out")]
            ins = [p for p in pins[root] if p.etype == "input"]
            for a in outs:
                for b in ins:
                    if a.ref != b.ref:
                        total += 1
                        good += a.at[0] < b.at[0]
    made.wired = round(drawn / needed, 3) if needed else None
    made.flow = round(good / total, 3) if total else None
    corners = 0
    at: dict[Point, list[tuple[Point, Point]]] = defaultdict(list)
    for w in sheet.wires:
        for p in w:
            at[p].append(w)
    for meeting in at.values():
        if len(meeting) == 2:
            (a, b), (c, d) = meeting
            corners += (a[0] == b[0]) != (c[0] == d[0])
    links = drawn + len(sheet.power)
    made.corners = round(corners / links, 2) if links else None


__all__ = ["MEANING", "Numbers", "measure"]
