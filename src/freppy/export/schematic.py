from __future__ import annotations

import math
import os
import re
import tempfile
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from ..ingest import IngestError, load
from ..ingest.kicad_cli import major
from ..ingest.kicad_files import KicadProject, locate, project_files, sheet_tree
from ..ingest.native import kicad_checks
from ..ingest.netlist import Netlist, read_netlist
from ..ingest.nets import clean_net, unescape_net
from ..models import Design, Finding, Part
from .patch import read_text, write_text
from .sexpr import ExportError, Raw, dump, n, node, nodes, parse
from .sheets import Box, Pin, Point, Sheet, Symbol, Wire, between, read_sheets, value_of
from .spans import Span

# The installed KiCad must be able to prove the result.
OLDEST, _FORMATS = 20211123, {9: 20250114, 10: 20260306, 11: 20261130}
_INSTANCES = 20221110
_AUTO = ("Net-(", "unconnected-(")
_FONT = 1.27
_ORDER = ("global_label", "label", "hierarchical_label", "no_connect", "junction", "wire", "symbol")
# Half of KiCad's usual pin distance.
_STEP = 12700
_ANGLES = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}
Key = tuple[str, str]


@dataclass
class SchematicPatch:
    """The sheets written, those that differ from the source, and what the user should know."""

    files: list[Path] = field(default_factory=list)
    changed: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _pins(design: Design) -> dict[Key, str | None]:
    return {(p.ref, x.number): x.net for p in design.parts for x in p.pins}


def _moves(original: Design, design: Design) -> dict[Key, str | None]:
    before = _pins(original)
    return {k: net for k, net in _pins(design).items() if k in before and before[k] != net}


def schematic_steps(original: Design, design: Design) -> list[str]:
    """What to do by hand in the schematic to get from one design to the other."""
    out = []
    before, old = _pins(original), {p.ref: p for p in original.parts}
    for part in design.parts:
        was = old.get(part.ref)
        if was is None:
            pins = ", ".join(f"pin {x.number} to {x.net}" for x in part.pins if x.net)
            what = f"{part.ref} ({part.value})" if part.value else part.ref
            out.append(f"In the schematic, add {what}" + (f" and connect {pins}" if pins else ""))
            continue
        if part.value != was.value:
            out.append(f'In the schematic, set the value of {part.ref} to "{part.value}"')
        if part.footprint != was.footprint:
            out.append(f'In the schematic, set the footprint of {part.ref} to "{part.footprint}"')
        for pin in part.pins:
            net = before.get((part.ref, pin.number))
            if pin.net == net:
                continue
            where = f"{part.ref} pin {pin.number}"
            if not pin.net:
                out.append(f"In the schematic, disconnect {where} from {net}")
            elif net:
                out.append(
                    f"In the schematic, disconnect {where} from {net} and connect it to {pin.net}"
                )
            else:
                out.append(f"In the schematic, connect {where} to {pin.net}")
    now = {p.ref for p in design.parts}
    return out + [f"In the schematic, remove {ref}" for ref in old if ref not in now]


def _overlap(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class _Patch:
    def __init__(self, project: KicadProject, original: Design, design: Design) -> None:
        self.project, self.original, self.design = project, original, design
        self.sheets = read_sheets(project.schematic)
        installed = min(max(major(), min(_FORMATS)), max(_FORMATS))
        for sheet in self.sheets.values():
            if not OLDEST <= sheet.version <= _FORMATS[installed]:
                raise ExportError(
                    f"{sheet.path.name} has format {sheet.version}; schematics can be changed "
                    f"from KiCad 6 to {installed} only"
                )
        self.base = read_netlist(project)
        self.used = set(re.findall(r"[0-9a-f-]{36}", "".join(s.text for s in self.sheets.values())))
        numbers = [m for s in self.sheets.values() for m in re.findall(r'"#PWR0*(\d+)"', s.text)]
        self.power = max(map(int, numbers), default=0)
        self.notes: list[str] = []
        self._new: dict[int, list[Box]] = {}
        self._routes_drawn: dict[int, list[list[Point]]] = {}

    def _id(self, sheet: Sheet) -> list:
        while True:
            made = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.design.name}/{len(self.used)}"))
            fresh = made not in self.used
            self.used.add(made if fresh else f"{made}/{len(self.used)}")
            if fresh:
                return n("uuid", made if sheet.version >= 20231120 else Raw(made))

    # Which sheet and symbol an edit is about

    def _placed(self, ref: str) -> list[tuple[Sheet, Symbol]]:
        found = [
            (sheet, s) for sheet in self.sheets.values() if sheet.uses for s in sheet.symbols
            if ref in s.refs
        ]  # fmt: skip
        if not found:
            raise ExportError(f"{ref} was not found in the schematic")
        for sheet, _ in found:
            if len(sheet.uses) > 1:
                raise ExportError(
                    f"{ref} is on {sheet.path.name}, which is used {len(sheet.uses)} times, "
                    "so a change would reach every copy"
                )
        return found

    def run(self) -> None:
        self._check_scope()
        old = {p.ref: p for p in self.original.parts}
        for part in self.design.parts:
            was = old[part.ref]
            for name in ("value", "footprint"):
                if getattr(part, name) != getattr(was, name):
                    self._set_field(part, name.capitalize(), getattr(part, name) or "")
        self.moves = _moves(self.original, self.design)
        self.names = self.base.names
        known = {n.name for n in self.original.nets} - set(self.names.values())
        if odd := sorted({net for net in self.moves.values() if net in known}):
            raise ExportError(f"the schematic has no net {', '.join(odd)}; only the board does")
        self.drawn = {id(s): self._drawn(s) for s in self.sheets.values() if len(s.uses) == 1}
        tips: list[tuple[Sheet, Pin, str | None]] = []
        for (ref, number), net in self.moves.items():
            found = [(s, x) for s, sym in self._placed(ref) for x in sym.pins if x.number == number]
            if not found:
                raise ExportError(f"{ref} pin {number} was not found in the schematic")
            tips += [(sheet, pin, net) for sheet, pin in found]
        done: set[tuple[int, Point]] = set()
        places = []
        for sheet, pin, net in tips:
            if (id(sheet), pin.at) in done:
                continue
            done.add((id(sheet), pin.at))
            self._cut(sheet, pin, net)
            places.append((sheet, pin, net))
        for sheet, pin, net in places:
            self._join(sheet, pin, net)

    def _check_scope(self) -> None:
        old, new = ({p.ref: p for p in d.parts} for d in (self.original, self.design))
        if odd := sorted(old.keys() ^ new.keys()):
            raise ExportError(
                f"added or removed parts need a drawing by hand: {', '.join(odd[:10])}"
            )
        free = {"value", "footprint", "pins", "joined", "placement", "label"}
        for ref, part in new.items():
            for name in Part.model_fields:
                if name not in free and getattr(part, name) != getattr(old[ref], name):
                    raise ExportError(f"{ref}: a changed {name} cannot be patched in")

    def _set_field(self, part: Part, name: str, value: str) -> None:
        for sheet, symbol in self._placed(part.ref):
            found = [p for p in nodes(symbol.item, "property") if p[1] == name and len(p) > 2]
            if len(found) != 1:
                raise ExportError(f"{part.ref} has no {name.lower()} field in the schematic")
            sheet.edits.replace(found[0].spots[2], dump([value])[1:-1])
            for holder, place in sheet.places(symbol.item):
                if own := node(place, name.lower()):
                    holder.edits.replace(own.spots[1], dump([value])[1:-1])

    # Taking a pin off its net

    def _cut(self, sheet: Sheet, pin: Pin, net: str | None) -> None:
        name, at = f"{pin.symbol.ref} pin {pin.number}", pin.at
        if pin.hidden:
            raise ExportError(f"{name} is hidden in the schematic")
        here = [x for s in sheet.live_symbols() for x in s.pins if x.at == at]
        rails = []
        for other in here:
            key = (other.symbol.ref, other.number)
            if other.symbol.power:
                rails.append(other.symbol)
            elif self.moves.get(key, "?") != net:
                raise ExportError(f"{name} touches {key[0]} pin {key[1]} in the schematic")
        if at in sheet.doors or at in sheet.marks:
            raise ExportError(f"{name} touches a sheet pin, a bus or a net class mark")
        wires = [w for w in sheet.live_wires() if at in w.ends]
        if any(between(at, *w.ends) for w in sheet.live_wires()) or len(wires) > 1:
            raise ExportError(f"{name} is in the middle of its net in the schematic")
        labels = [x for x, p in sheet.left(sheet.labels) if p == at]
        for item, p in sheet.left(sheet.open):
            if p == at:
                sheet.remove(item)
        if self._only_serves(sheet, at):
            self._clear(sheet, at)
            return
        if labels or rails:
            raise ExportError(f"{name} has the label or power symbol of a shared wire on it")
        for item, p in sheet.left(sheet.junctions):
            if p == at:
                sheet.remove(item)
        if wires:
            self._shorten(sheet, wires[0], at)

    def _cluster(self, sheet: Sheet, at: Point):
        where = sheet.clusters()
        mine = where.get(at, at)
        return lambda p: where.get(p, p) == mine

    def _only_serves(self, sheet: Sheet, at: Point) -> bool:
        """Whether nothing but pins at `at` hangs on this drawn net."""
        same = self._cluster(sheet, at)
        if any(same(p) for p in [*sheet.doors, *sheet.marks]):
            return False
        if any(x[0] == "hierarchical_label" and same(p) for x, p in sheet.left(sheet.labels)):
            return False
        rails = 0
        for symbol in sheet.live_symbols():
            for pin in symbol.pins:
                if pin.at != at and not symbol.power and same(pin.at):
                    return False
                if symbol.power and same(pin.at):
                    rails += 1
                    if len(symbol.pins) > 1 or "FLAG" in value_of(symbol.item, "Value"):
                        return False
        return rails < 2

    def _clear(self, sheet: Sheet, at: Point) -> None:
        same = self._cluster(sheet, at)
        gone = [w.item for w in sheet.live_wires() if same(w.ends[0])]
        gone += [x for x, p in sheet.left(sheet.labels) + sheet.left(sheet.junctions) if same(p)]
        gone += [
            s.item for s in sheet.live_symbols() if s.power and any(same(p.at) for p in s.pins)
        ]
        for item in gone:
            sheet.remove(item)

    def _shorten(self, sheet: Sheet, wire: Wire, start: Point) -> None:
        """Take the wire back from a pin to the first place where something else hangs on it."""
        while True:
            end = wire.ends[1 - wire.ends.index(start)]
            stops = [p for _, p in sheet.left(sheet.labels) + sheet.left(sheet.junctions)]
            stops += [*sheet.doors, *sheet.marks]
            stops += [x.at for s in sheet.live_symbols() for x in s.pins]
            others = [w for w in sheet.live_wires() if w is not wire]
            ahead = [
                p for p in stops + [e for w in others for e in w.ends] if between(p, start, end)
            ]
            if ahead:
                near = min(ahead, key=lambda p: (p[0] - start[0]) ** 2 + (p[1] - start[1]) ** 2)
                spots = list(nodes(node(wire.item, "pts"), "xy"))
                xy = spots[wire.ends.index(start)]
                sheet.edits.replace((xy.start, xy.end), dump(n("xy", near[0] / 1e4, near[1] / 1e4)))
                wire.ends[wire.ends.index(start)] = near
                return
            sheet.remove(wire.item)
            following = [w for w in others if end in w.ends]
            if end in stops or len(following) != 1:
                return
            wire, start = following[0], end

    # Putting it on the other net

    def _drawn(self, sheet: Sheet) -> dict[str, dict[str, list]]:
        """For each net with pins on this sheet, the labels and power symbols drawn on it."""
        where = sheet.clusters()
        nets: dict[Point, str] = {}
        for symbol in sheet.symbols:
            for pin in symbol.pins:
                if not symbol.power and (name := self.names.get((symbol.ref, pin.number))):
                    nets[where[pin.at]] = name
        out: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        for item, p in sheet.labels:
            if name := nets.get(where[p]):
                out[name][str(item[0])].append(str(item[1]))
        for symbol in sheet.symbols:
            if (
                symbol.power
                and len(symbol.pins) == 1
                and "FLAG" not in value_of(symbol.item, "Value")
            ):
                name = nets.get(where[symbol.pins[0].at]) or value_of(symbol.item, "Value")
                out[name]["power"].append(symbol)
        return out

    def _join(self, sheet: Sheet, pin: Pin, net: str | None) -> None:
        name = f"{pin.symbol.ref} pin {pin.number}"
        if net is None:
            mark = n("no_connect", n("at", pin.at[0] / 1e4, pin.at[1] / 1e4), self._id(sheet))
            self._add(sheet, mark)
            return
        drawn = self.drawn[id(sheet)].get(net, {})
        for symbol in drawn.get("power", []):
            if self._add_power(sheet, symbol, pin):
                return
        choices = self._labels(sheet, net, drawn)
        if not choices:
            raise ExportError(
                f"{net} has no label or power symbol that {name} could use on {sheet.path.name}"
            )
        for route, angle in self._routes(pin):
            for kind, text in choices:
                if self._add_label(sheet, kind, text, route, angle):
                    return
        raise ExportError(f"there is no free room for a label at {name}")

    def _labels(self, sheet: Sheet, net: str, drawn: dict) -> list[tuple[str, str]]:
        found = [
            ("label", t) for t in (*drawn.get("label", []), *drawn.get("hierarchical_label", []))
        ]
        found += [("global_label", t) for t in drawn.get("global_label", [])]
        if not found and self._is_global(net):
            found = [("global_label", net)]
        if not found and net not in self.names.values():
            path = sheet.uses[0][1]
            if not net.startswith("/"):
                found = [("global_label", net)]
            elif net.startswith(path) and "/" not in net[len(path) :]:
                found = [("label", net[len(path) :])]
        return list(dict.fromkeys(found))

    def _is_global(self, net: str) -> bool:
        for sheet in self.sheets.values():
            if any(
                x[0] == "global_label" and unescape_net(str(x[1])) == net for x, _ in sheet.labels
            ):
                return True
            if any(s.power and value_of(s.item, "Value") == net for s in sheet.symbols):
                return True
        return False

    @staticmethod
    def _routes(pin: Pin) -> list[tuple[list[Point], int]]:
        """Ways from the pin to a label and its angle, the shortest first."""
        x, y = pin.outward
        sides = [(-y, x), (y, -x)]
        found = []
        for out in range(5):
            for side in sides:
                for along in range(9 if out < 3 else 1):
                    bend = (pin.at[0] + x * out * _STEP, pin.at[1] + y * out * _STEP)
                    end = (bend[0] + side[0] * along * _STEP, bend[1] + side[1] * along * _STEP)
                    route = list(dict.fromkeys([pin.at, bend, end]))
                    # A label runs on from its wire, or stands across it, never back over the part.
                    ways = [side, (x, y)] if along else [(x, y), *sides]
                    found += [(route, _ANGLES[way]) for way in ways]
        return sorted(found, key=lambda f: sum(math.dist(a, b) for a, b in pairwise(f[0])))

    def _free(self, sheet: Sheet, box: Box, skip: int = 0) -> bool:
        """Whether a box, in mm, covers nothing that is drawn."""
        for wire in sheet.live_wires():
            (x1, y1), (x2, y2) = ((p[0] / 1e4, p[1] / 1e4) for p in wire.ends)
            if _overlap(box, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))):
                return False
        for symbol in sheet.live_symbols():
            if symbol.body and id(symbol.item) != skip and _overlap(box, symbol.body):
                return False
        for item, p in sheet.left(sheet.labels):
            angle = int(float((node(item, "at")[3:4] or [0])[0])) % 360
            if _overlap(box, _label_box(str(item[0]), str(item[1]), p, angle)):
                return False
        for item in nodes(sheet.root, "sheet"):
            (x, y), (w, h) = ([float(v) for v in node(item, k)[1:3]] for k in ("at", "size"))
            if _overlap(box, (x, y, x + w, y + h)):
                return False
        return not any(_overlap(box, b) for b in self._new.get(id(sheet), []))

    def _add_label(
        self, sheet: Sheet, kind: str, text: str, route: list[Point], angle: int
    ) -> bool:
        at = route[-1]
        boxes = [_label_box(kind, text, at, angle), *(_wire_box(*x) for x in pairwise(route))]
        if not all(self._free(sheet, box) for box in boxes) or self._hits(sheet, route):
            return False
        for a, b in pairwise(route):
            pts = n("pts", *(n("xy", p[0] / 1e4, p[1] / 1e4) for p in (a, b)))
            stroke = n("stroke", n("width", 0), n("type", Raw("default")))
            self._add(sheet, n("wire", pts, stroke, self._id(sheet)))
        boxes[1:] = [_wire_box(*x, grow=0.1) for x in pairwise(route)]
        side = Raw("right" if angle in (180, 270) else "left")
        font = n("font", n("size", _FONT, _FONT))
        x, y = at[0] / 1e4, at[1] / 1e4
        where = n("at", x, y, angle)
        if kind == "label":
            made = n(kind, text, where, n("effects", font, n("justify", side, Raw("bottom"))),
                     self._id(sheet))  # fmt: skip
        else:
            made = n(kind, text, n("shape", Raw("passive")), where,
                     n("effects", font, n("justify", side)), self._id(sheet))  # fmt: skip
        self._add(sheet, made)
        self._new.setdefault(id(sheet), []).extend(boxes)
        self._routes_drawn.setdefault(id(sheet), []).append(route)
        return True

    def _hits(self, sheet: Sheet, route: list[Point]) -> bool:
        """Whether a new wire meets anything that KiCad would connect to it."""
        legs = list(pairwise(route))
        live = [w.ends for w in sheet.live_wires()]
        live += [x for r in self._routes_drawn.get(id(sheet), []) for x in pairwise(r)]
        spots = [p for _, p in sheet.left(sheet.labels) + sheet.left(sheet.junctions)]
        spots += [p for _, p in sheet.left(sheet.open)] + sheet.doors + sheet.marks
        spots += [x.at for s in sheet.live_symbols() for x in s.pins]
        spots += [p for ends in live for p in ends]
        if any(p != route[0] and (p == b or between(p, a, b)) for p in spots for a, b in legs):
            return True
        return any(between(p, *ends) for ends in live for p in route)

    def _add_power(self, sheet: Sheet, like: Symbol, pin: Pin) -> bool:
        """A copy of a power symbol on this sheet, moved to the pin."""
        rows = [
            (project, path)
            for project in nodes(node(like.item, "instances") or [], "project")
            for path in nodes(project, "path")
            if path[1] == sheet.uses[0][0]
        ]
        if sheet.version < _INSTANCES or len(rows) != 1 or like.body is None:
            return False
        dx, dy = ((a - b) / 1e4 for a, b in zip(pin.at, like.pins[0].at, strict=True))
        x1, y1, x2, y2 = like.body
        box = (x1 + dx - 0.1, y1 + dy - 0.1, x2 + dx + 0.1, y2 + dy + 0.1)
        # Its foot stands on the pin, so the pin's own symbol is met at the edge only.
        mine = pin.symbol.body
        inner = (box[0] + 0.2, box[1] + 0.2, box[2] - 0.2, box[3] - 0.2)
        if not self._free(sheet, box, skip=id(pin.symbol.item)) or (mine and _overlap(inner, mine)):
            return False
        made = parse(sheet.text[like.item.start : like.item.end])
        for item in (made, *nodes(made, "property")):
            spot = node(item, "at")
            spot[1:3] = [float(spot[1]) + dx, float(spot[2]) + dy]
        self.power += 1
        ref = f"#PWR{self.power:03d}"
        next(p for p in nodes(made, "property") if p[1] == "Reference")[2] = ref
        for item in (made, *nodes(made, "pin")):
            if own := node(item, "uuid"):
                own[:] = self._id(sheet)
        name = rows[0][0][1]
        path = n("path", rows[0][1][1], n("reference", ref), n("unit", Raw("1")))
        node(made, "instances")[1:] = [n("project", name, path)]
        sheet.edits.add_after(self._last(sheet, "symbol"), made)
        self._new.setdefault(id(sheet), []).append(box)
        return True

    @staticmethod
    def _last(sheet: Sheet, *kinds: str) -> Span:
        for kind in (*kinds, *_ORDER):
            if found := list(nodes(sheet.root, kind)):
                return found[-1]
        raise ExportError(f"{sheet.path.name} is empty")

    def _add(self, sheet: Sheet, item: list) -> None:
        sheet.edits.add_after(self._last(sheet, str(item[0])), item)

    # Proof

    def prove(self, after: Netlist) -> None:
        """KiCad's netlist may differ from the one before in the edited pins only."""

        def fail(what: str) -> None:
            raise ExportError(f"KiCad reads the changed schematic differently: {what}")

        old, new = ({p.ref: p for p in x.parts} for x in (self.base, after))
        if old.keys() != new.keys():
            fail("its parts")
        first, last = ({p.ref: p for p in d.parts} for d in (self.original, self.design))
        for ref, part in old.items():
            want = part.model_copy(deep=True)
            for name in ("value", "footprint"):
                if ref in last and getattr(first[ref], name) != getattr(last[ref], name):
                    setattr(want, name, getattr(last[ref], name))
            a, b = (
                p.model_dump(exclude={"pins", *({"dnp"} if want.value != part.value else ())})
                for p in (want, new[ref])
            )
            if a != b:
                fail(ref)
            a, b = ([(x.number, x.name, x.etype) for x in p.pins] for p in (want, new[ref]))
            if a != b:
                fail(f"the pins of {ref}")
        wanted = {**self.base.names}
        for (ref, number), net in self.moves.items():
            wanted[ref, number] = net or f"unconnected-({ref}-Pad{number})"
        if wanted.keys() != after.names.keys():
            fail("its pins")
        want, got = _groups(wanted), _groups(after.names)
        if want.keys() != got.keys():
            odd = sorted({pin for g in want.keys() ^ got.keys() for pin in g} - self.moves.keys())
            fail("the connections of " + ", ".join(f"{r}.{p}" for r, p in odd[:5] or self.moves))
        for pins, name in want.items():
            if name != got[pins]:
                if not (name.startswith(_AUTO) and got[pins].startswith(_AUTO)):
                    fail(f"net {name} becomes {got[pins]}")
                if clean_net(name) and clean_net(got[pins]):
                    self.notes.append(f"KiCad now calls the unnamed net {name} {got[pins]}")


def _groups(names: dict[Key, str]) -> dict[frozenset[Key], str]:
    found: dict[str, set[Key]] = defaultdict(set)
    for pin, name in names.items():
        found[name].add(pin)
    return {frozenset(pins): name for name, pins in found.items()}


def _label_box(kind: str, text: str, at: Point, angle: int) -> Box:
    x, y = at[0] / 1e4, at[1] / 1e4
    long = max(len(text), 1) * _FONT * 0.95 + (2 if kind != "label" else 0)
    low, high = (0.2, 1.8) if kind == "label" else (-0.9, 0.9)
    return {
        0: (x + 0.1, y - high, x + long, y - low),
        180: (x - long, y - high, x - 0.1, y - low),
        90: (x - high, y - long, x - low, y - 0.1),
        270: (x - high, y + 0.1, x - low, y + long),
    }.get(angle, (x, y, x, y))


def _wire_box(a: Point, b: Point, grow: float = 0.3) -> Box:
    """A strip around a wire, set back at its start, where the pin is."""
    (x1, y1), (x2, y2) = ((p[0] / 1e4, p[1] / 1e4) for p in (a, b))
    x1 += math.copysign(0.4, x2 - x1) if x1 != x2 else 0
    y1 += math.copysign(0.4, y2 - y1) if y1 != y2 else 0
    return min(x1, x2) - grow, min(y1, y2) - grow, max(x1, x2) + grow, max(y1, y2) + grow


def patch_kicad_sch(design: Design, folder: Path, original: Design | None = None) -> SchematicPatch:
    """Write the schematic `design` came from, with its edits patched in, into `folder`.

    All sheets are written, at their places relative to the project; those without an edit are
    exact copies. KiCad's netlist of the result must differ in the edited pins and fields only.
    Otherwise, or when an edit does not fit, raises ExportError and writes nothing;
    `schematic_steps` then says what to do by hand.
    """
    source = Path(design.source)
    project = locate(source) if design.format == "kicad" and source.exists() else None
    if project is None or project.schematic is None:
        raise ExportError(f"{design.name} has no KiCad schematic to patch")
    old = original or load(design.source)
    try:
        patch = _Patch(project, old, design)
        patch.run()
        home = project.schematic.parent.resolve()
        out = {}
        for path, sheet in patch.sheets.items():
            if not path.is_relative_to(home):
                raise ExportError(f"{path.name} lies outside the project folder")
            out[path.relative_to(home)] = sheet
        changed = {name: s.edits.apply() for name, s in out.items() if s.edits}
        if changed:
            patch.prove(_netlist(project, home, changed))
    except IngestError as error:
        raise ExportError(f"KiCad could not read the schematic: {error}") from None
    folder = Path(folder)
    made = SchematicPatch(notes=patch.notes)
    for name in out:
        if (folder / name).exists() or (folder / name).is_symlink():
            raise FileExistsError(f"{folder / name} already exists")
    for name, sheet in out.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        write_text(folder / name, changed.get(name, sheet.text))
        made.files.append(folder / name)
        if name in changed:
            made.changed.append(folder / name)
    return made


def new_erc(source: Path | str, folder: Path) -> list[Finding]:
    """What ERC reports on the sheets in `folder` but not on the project of `source`."""
    project = locate(Path(source))
    if project is None or project.schematic is None:
        raise ExportError(f"{source} has no KiCad schematic")
    home = project.schematic.parent.resolve()
    sheets = [p.resolve().relative_to(home) for p in sheet_tree(project.schematic)]
    changed = {name: read_text(Path(folder) / name) for name in sheets}
    found = []
    for texts in ({}, changed):
        with _copied(project, home, texts) as copy:
            found.append(kicad_checks(copy))
        if failed := next((f for f in found[-1] if f.rule == "erc_not_run"), None):
            raise IngestError(failed.detail)

    def key(f: Finding) -> tuple:
        return f.rule, f.title, tuple(sorted((loc.ref or "", loc.pin or "") for loc in f.locations))

    known = Counter(key(f) for f in found[0])
    out = []
    for f in found[1]:
        if known[key(f)]:
            known[key(f)] -= 1
        # A copied symbol differs from its library as much as the one it was copied from.
        elif not f.rule.startswith("erc_lib_symbol"):
            out.append(f)
    return out


def _netlist(project: KicadProject, home: Path, changed: dict[Path, str]) -> Netlist:
    with _copied(project, home, changed) as copy:
        return read_netlist(copy)


@contextmanager
def _copied(project: KicadProject, home: Path, changed: dict[Path, str]) -> Iterator[KicadProject]:
    """A copy of the project without its board, with some sheets replaced."""
    files = [p for p in project_files(project.source) if p.suffix != ".kicad_pcb"]
    files = [p for p in files if p.is_file()]
    root = Path(os.path.commonpath([home, *(p.resolve().parent for p in files)]))
    with tempfile.TemporaryDirectory(prefix="freppy-sch-") as tmp:
        base = Path(tmp).resolve()
        for path in files:
            target = base / path.resolve().relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            inside = path.resolve().is_relative_to(home)
            name = path.resolve().relative_to(home) if inside else None
            if name in changed:
                write_text(target, changed[name])
            else:
                target.write_bytes(path.read_bytes())
        spot = base / project.schematic.resolve().relative_to(root)
        yield KicadProject(spot, project.name, spot, None)
