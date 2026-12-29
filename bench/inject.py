"""Seeded faults written into KiCad schematics, each checked against the netlist it should produce."""

from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from .cases import Truth
from .kicad import KicadError, NetDiff, Netlist, diff, netlist
from .sexp import Node, edit, parse, quote

Point = tuple[float, float]
_LABELS = ("label", "global_label", "hierarchical_label")
_SUPPLY = re.compile(r"^/?(?:\+|V[A-Z]*|AVDD|DVDD|3V3|5V)", re.IGNORECASE)
_GROUND = re.compile(r"(?:^|/)(?:A|D|P|S)?GND", re.IGNORECASE)
_SWAPS = [("SDA", "SCL"), ("TX", "RX"), ("TXD", "RXD"), ("MOSI", "MISO"), ("D+", "D-")]
_FEEDBACK = re.compile(r"^V?(?:FB|ADJ)$", re.IGNORECASE)
_PULLED = re.compile(r"SDA|SCL|RESET|RST|(?:^|[/_])EN$|BOOT|CS|INT|CMD", re.IGNORECASE)


class NoSite(ValueError):
    pass


@dataclass
class Symbol:
    path: Path
    node: Node
    ref: str
    pins: dict[str, Point]


@dataclass
class Attempt:
    texts: dict[Path, str]
    truth: Truth
    check: Callable[[NetDiff], bool]


def _at(node: Node) -> tuple[float, float, float]:
    at = node.child("at")
    x, y, *rest = at.numbers() if at else (0.0, 0.0)
    return x, y, rest[0] if rest else 0.0


def _point(x: float, y: float) -> Point:
    return round(x, 2), round(y, 2)


def place(pin: Point, origin: tuple[float, float, float], mirror: str) -> Point:
    """Library coordinates have y pointing up; sheets have it pointing down."""
    x, y = pin[0], -pin[1]
    for _ in range(round(origin[2] / 90) % 4):
        x, y = y, -x
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    return _point(origin[0] + x, origin[1] + y)


def _symbols(path: Path, root: Node) -> Iterator[Symbol]:
    lib = root.child("lib_symbols")
    known = {s.value(1): s for s in lib.children("symbol")} if lib else {}
    for node in root.children("symbol"):
        name = node.child("lib_name") or node.child("lib_id")
        body = known.get(name.value(1)) if name else None
        projects = list(node.walk("project"))
        own = [p for p in projects if p.value(1) == "design"] or projects
        refs = {r.value(1) for p in own for r in p.walk("reference")}
        if body is None or len(refs) != 1:
            continue
        unit = node.child("unit")
        wanted = {"0", unit.value(1) if unit else "1"}
        mirror = node.child("mirror")
        pins = {}
        for part in body.children("symbol"):
            if part.value(1).rsplit("_", 2)[-2] not in wanted:
                continue
            for pin in part.children("pin"):
                number = pin.child("number")
                x, y, _ = _at(pin)
                pins[number.value(1) if number else ""] = place(
                    (x, y), _at(node), mirror.value(1) if mirror else ""
                )
        yield Symbol(path, node, refs.pop(), pins)


class Sheets:
    def __init__(self, schematic: Path) -> None:
        self.texts = {p: p.read_text() for p in sorted(schematic.parent.rglob("*.kicad_sch"))}
        self.roots = {p: parse(t) for p, t in self.texts.items()}
        self.symbols = [s for p, r in self.roots.items() for s in _symbols(p, r)]

    def of(self, ref: str) -> list[Symbol]:
        return [s for s in self.symbols if s.ref == ref]


def _prop(node: Node, name: str) -> Node:
    return next(p for p in node.children("property") if p.value(1) == name)


def _set_value(symbol: Symbol, value: str) -> tuple[int, int, str]:
    atom = _prop(symbol.node, "Value").atoms()[2]
    return atom.start, atom.end, quote(value)


def _remove(sheets: Sheets, refs: list[str]) -> dict[Path, str]:
    """Delete parts together with the wire stubs and power symbols that served only them."""
    out = {}
    for path, root in sheets.roots.items():
        gone = [s for r in refs for s in sheets.of(r) if s.path == path]
        if not gone:
            continue
        dropped: list[Node] = [s.node for s in gone]
        wires = {}
        for wire in root.children("wire"):
            pts = wire.child("pts")
            ends = [_point(*xy.numbers()) for xy in pts.children("xy")] if pts else []
            if len(ends) == 2:
                wires[id(wire)] = (wire, ends)
        anchors: Counter[Point] = Counter()
        powers: dict[Point, Node] = {}
        for symbol in sheets.symbols:
            if symbol.path == path and all(symbol.node is not d for d in dropped):
                for point in symbol.pins.values():
                    if symbol.ref.startswith("#"):
                        powers[point] = symbol.node
                    else:
                        anchors[point] += 1
        for node in root.children(*_LABELS, "no_connect"):
            anchors[_point(*_at(node)[:2])] += 1
        for sheet in root.children("sheet"):
            for pin in sheet.children("pin"):
                anchors[_point(*_at(pin)[:2])] += 1
        junctions = {_point(*_at(j)[:2]): j for j in root.children("junction")}

        todo = [p for s in gone for p in s.pins.values()]
        while todo:
            point = todo.pop()
            if anchors[point]:
                continue
            touching = [w for w in wires.values() if point in w[1]]
            passing = [w for w in wires.values() if point not in w[1] and _on(point, w[1])]
            if passing:
                if not touching and point in junctions:
                    dropped.append(junctions.pop(point))
                continue
            if len(touching) > 1:
                if len(touching) == 2 and point in junctions:
                    dropped.append(junctions.pop(point))
                continue
            if touching:
                wire, ends = touching[0]
                if point in powers:
                    dropped.append(powers.pop(point))
                del wires[id(wire)]
                dropped.append(wire)
                todo += [e for e in ends if e != point]
            elif point in powers:
                dropped.append(powers.pop(point))
        out[path] = edit(sheets.texts[path], [(n.start, n.end, "") for n in dropped])
    return out


def _on(p: Point, ends: list[Point]) -> bool:
    (x1, y1), (x2, y2) = ends
    cross = (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)
    inside = min(x1, x2) <= p[0] <= max(x1, x2) and min(y1, y2) <= p[1] <= max(y1, y2)
    return abs(cross) < 1e-6 and inside


def _pins_of(net: Netlist, ref: str) -> dict[str, str]:
    return {pin: name for (r, pin), name in net.pins.items() if r == ref}


def _two_pin(net: Netlist, prefix: str) -> Iterator[tuple[str, str, str]]:
    for ref in sorted(net.parts):
        if re.fullmatch(prefix + r"\d+", ref) and not net.parts[ref][0].upper().startswith("NA"):
            pins = _pins_of(net, ref)
            if len(pins) == 2:
                a, b = (pins[k] for k in sorted(pins))
                if a != b:
                    yield ref, a, b


def _ic_pins(net: Netlist, name: str) -> list[str]:
    return sorted(f"{r}.{p}" for r, p in net.net(name) if re.match(r"(?:U|IC)\d", r))


def _refs(pins: list[str]) -> list[str]:
    return sorted({p.split(".")[0] for p in pins})


def _truth(op: str, kinds: list[str], pins: list[str], nets: list[str], text: str, refs=()):
    return Truth(
        id=op,
        kinds=kinds,
        refs=sorted({*refs, *_refs(pins)}),
        pins=pins,
        nets=nets,
        description=text,
        evidence="injected",
    )


def swapped_signals(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    for path, root in sheets.roots.items():
        labels = list(root.children(*_LABELS))
        for a, b in _SWAPS:
            for first in labels:
                name = first.value(1)
                if a not in name.upper() or b in name.upper():
                    continue
                at = name.upper().index(a)
                other = name[:at] + (b if name[at].isupper() or a[0] == "D" else b.lower())
                other += name[at + len(a) :]
                for second in labels:
                    if second.value(1) != other:
                        continue
                    x, y = first.atoms()[1], second.atoms()[1]
                    text = edit(
                        sheets.texts[path],
                        [(x.start, x.end, quote(other)), (y.start, y.end, quote(name))],
                    )
                    truth = _truth(
                        "swapped_signals",
                        ["swapped_signals", "wrong_connection", "contention"],
                        [],
                        [],
                        f"{name} and {other} are exchanged at one end.",
                    )
                    yield Attempt({path: text}, truth, lambda d: not (d.added or d.removed))


def _removal(sheets: Sheets, refs: list[str], truth: Truth) -> Iterator[Attempt]:
    if texts := _remove(sheets, refs):
        yield Attempt(texts, truth, lambda d: d.removed == set(refs) and not (d.moved or d.changed))


def missing_pullup(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    pulls = [
        (ref, a if _SUPPLY.match(b) else b)
        for ref, a, b in _two_pin(net, "R")
        if bool(_SUPPLY.match(a)) != bool(_SUPPLY.match(b))
    ]
    count = Counter(signal for _, signal in pulls)
    for ref, signal in pulls:
        pins = _ic_pins(net, signal)
        if count[signal] == 1 and pins and _PULLED.search(signal) and not _GROUND.search(signal):
            text = f"The pull-up {ref} on {signal} is missing."
            truth = _truth("missing_pullup", ["missing_pull", "floating_pin"], pins, [signal], text)
            yield from _removal(sheets, [ref], truth)


def missing_cc(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    for ref, a, b in _two_pin(net, "R"):
        ground, signal = (a, b) if _GROUND.search(a) else (b, a)
        pins = [k for k in net.net(signal) if re.fullmatch(r"CC[12]", net.names[k])]
        if _GROUND.search(ground) and pins:
            names = [f"{r}.{p}" for r, p in pins]
            text = f"The CC pull-down {ref} is missing."
            truth = _truth(
                "missing_cc", ["missing_cc", "missing_pull", "floating_pin"], names, [], text
            )
            yield from _removal(sheets, [ref], truth)


def missing_decoupling(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    caps: dict[str, list[str]] = {}
    for ref, a, b in _two_pin(net, "C"):
        if bool(_GROUND.search(a)) != bool(_GROUND.search(b)):
            caps.setdefault(b if _GROUND.search(a) else a, []).append(ref)
    for rail, refs in sorted(caps.items()):
        supply = [
            f"{r}.{p}"
            for r, p in sorted(net.net(rail))
            if re.match(r"(?:U|IC)\d", r)
            and re.match(
                r"A?V(?:CC|DD|IN|OUT|S|CAP|REG|BAT)|\d?V?3V3", net.names[(r, p)], re.IGNORECASE
            )
        ]
        if supply and len(refs) <= 3:
            text = f"All capacitors on {rail} are missing: {', '.join(refs)}."
            truth = _truth(
                "missing_decoupling", ["missing_decoupling", "missing_part"], supply, [rail], text
            )
            yield from _removal(sheets, refs, truth)


def wrong_divider(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    for key, name in sorted(net.names.items()):
        if not _FEEDBACK.match(name):
            continue
        signal = net.pins[key]
        ends = {r: (b if a == signal else a) for r, a, b in _two_pin(net, "R") if signal in (a, b)}
        low = [r for r, other in ends.items() if _GROUND.search(other)]
        high = [r for r in ends if r not in low]
        if len(low) != 1 or len(high) != 1 or net.parts[low[0]][0] == net.parts[high[0]][0]:
            continue
        pair = [sheets.of(high[0]), sheets.of(low[0])]
        if any(len(p) != 1 for p in pair):
            continue
        values = (net.parts[low[0]][0], net.parts[high[0]][0])
        changes: dict[Path, list[tuple[int, int, str]]] = {}
        for (symbol,), value in zip(pair, values, strict=True):
            changes.setdefault(symbol.path, []).append(_set_value(symbol, value))
        refs = [high[0], low[0]]
        text = f"The feedback resistors {refs[0]} and {refs[1]} have each other's value."
        truth = _truth(
            "wrong_divider", ["wrong_value"], [f"{key[0]}.{key[1]}"], [signal], text, refs
        )
        texts = {p: edit(sheets.texts[p], c) for p, c in changes.items()}
        yield Attempt(texts, truth, lambda d, r=set(refs): set(d.changed) == r and not d.moved)


def reversed_diode(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    for ref, a, b in _two_pin(net, "D"):
        found = sheets.of(ref)
        if len(found) != 1:
            continue
        atoms = found[0].node.child("at").atoms()
        turned = (float(atoms[3].text) + 180) % 360
        text = edit(sheets.texts[found[0].path], [(atoms[3].start, atoms[3].end, f"{turned:g}")])
        pins = [f"{ref}.{p}" for p in sorted(_pins_of(net, ref))]
        truth = _truth(
            "reversed_diode", ["reversed_polarity"], pins, [a, b], f"{ref} is fitted backwards."
        )
        yield Attempt(
            {found[0].path: text},
            truth,
            lambda d, r=ref: {k[0] for k in d.moved} >= {r} and not (d.added or d.removed),
        )


def overvoltage(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    low = re.compile(r"\+?(?:3V3|3\.3V)")
    high = re.compile(r"\+?(?:5V|VBUS|\+?12V)$")
    rails = sorted({n for n in net.pins.values() if high.match(n)})
    for symbol in sheets.symbols:
        value = _prop(symbol.node, "Value").value(2)
        if not symbol.ref.startswith("#PWR") or not low.fullmatch(value):
            continue
        for rail in rails:
            lib = symbol.node.child("lib_id").atoms()[1]
            changes = [_set_value(symbol, rail), (lib.start, lib.end, quote(f"power:{rail}"))]
            text = edit(sheets.texts[symbol.path], changes)
            truth = _truth(
                "overvoltage",
                ["overvoltage", "wrong_supply"],
                [],
                [rail],
                f"One {value} supply connection goes to {rail}.",
            )
            yield Attempt({symbol.path: text}, truth, lambda d: not (d.added or d.removed))


_LIKELY_REQUIRED = re.compile(
    r"^(?:V(?:DD|CC|SS)\w*|AVDD|GND|AGND|EN|~\{?(?:RST|RESET|OE|CS)\}?\w*|BOOT0?|VREF\+?|COMP|FB|STB\d?|OE)$",
    re.IGNORECASE,
)


def unconnected_pin(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    """The author marks a needed pin as unused, so ERC stays quiet."""
    for symbol in sheets.symbols:
        if not re.match(r"(?:U|IC)\d", symbol.ref):
            continue
        root = sheets.roots[symbol.path]
        for number, point in symbol.pins.items():
            name = net.names.get((symbol.ref, number), "")
            if not _LIKELY_REQUIRED.match(name) or list(symbol.pins.values()).count(point) > 1:
                continue
            nodes = [
                n
                for n in root.children("wire")
                if point in [_point(*xy.numbers()) for xy in n.child("pts").children("xy")]
            ]
            nodes += [n for n in root.children(*_LABELS) if _point(*_at(n)[:2]) == point]
            nodes += [
                s.node
                for s in sheets.symbols
                if s.path == symbol.path and s.ref.startswith("#") and point in s.pins.values()
            ]
            if len(nodes) != 1:
                continue
            mark = (
                f"(no_connect (at {point[0]:g} {point[1]:g}) "
                '(uuid "00000000-0000-4000-8000-000000000001"))'
            )
            text = edit(sheets.texts[symbol.path], [(nodes[0].start, nodes[0].end, mark)])
            pin = f"{symbol.ref}.{number}"
            truth = _truth(
                "unconnected_pin",
                ["floating_pin", "missing_connection"],
                [pin],
                [],
                f"{pin} ({name}) is marked as not connected.",
            )
            yield Attempt(
                {symbol.path: text},
                truth,
                lambda d, k=(symbol.ref, number): (
                    k in d.moved and len(d.moved) <= 2 and not (d.added or d.removed)
                ),
            )


def wrong_pin_order(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    """Two pin numbers of a three-pin transistor or regulator symbol are exchanged."""
    for path, root in sheets.roots.items():
        for body in root.child("lib_symbols").children("symbol"):
            users = {
                s.ref
                for s in sheets.symbols
                if s.path == path
                and (s.node.child("lib_name") or s.node.child("lib_id")).value(1) == body.value(1)
            }
            pins = [p for part in body.children("symbol") for p in part.children("pin")]
            if len(users) != 1 or not re.match(r"(?:Q|U)\d", ref := next(iter(users))):
                continue
            if (
                len(pins) != 3
                or len({net.pins.get((ref, p.child("number").value(1))) for p in pins}) != 3
            ):
                continue
            for a, b in ((pins[0], pins[1]), (pins[1], pins[2]), (pins[0], pins[2])):
                x, y = (p.child("number").atoms()[1] for p in (a, b))
                one, two = a.child("number").value(1), b.child("number").value(1)
                changes = [(x.start, x.end, quote(two)), (y.start, y.end, quote(one))]
                truth = _truth(
                    "wrong_pin_order",
                    ["wrong_pinout", "swapped_signals"],
                    [f"{ref}.{one}", f"{ref}.{two}"],
                    [],
                    f"The symbol of {ref} exchanges pins {one} and {two}.",
                )
                yield Attempt(
                    {path: edit(sheets.texts[path], changes)},
                    truth,
                    lambda d, r=ref: (
                        {k[0] for k in d.moved} >= {r} and not (d.added or d.removed or d.changed)
                    ),
                )


_PACKAGES = [
    (r"SOIC-8_3\.9x4\.9mm_P1\.27mm", "SOIC-8_5.23x5.23mm_P1.27mm"),
    (r"SOT-23-5", "SOT-353_SC-70-5"),
    (r"SOT-23-6", "SOT-363_SC-70-6"),
    (r"SOT-23(?=\"|$)", "SOT-323_SC-70"),
    (r"TSSOP-(\d+)_4\.4x[\d.]+mm_P0\.65mm", "SOIC-16_3.9x9.9mm_P1.27mm"),
]


def wrong_footprint(sheets: Sheets, net: Netlist) -> Iterator[Attempt]:
    """A package of the same pin count and another size than the ordered part."""
    for ref in sorted(net.parts):
        found = sheets.of(ref)
        if not re.match(r"(?:U|IC|Q)\d", ref) or len(found) != 1:
            continue
        atom = _prop(found[0].node, "Footprint").atoms()[2]
        old = _prop(found[0].node, "Footprint").value(2)
        for pattern, new in _PACKAGES:
            hit = re.search(pattern, old)
            if not hit or (hit.lastindex and hit[1] != "16"):
                continue
            changed = old[: hit.start()] + new
            text = edit(sheets.texts[found[0].path], [(atom.start, atom.end, quote(changed))])
            truth = _truth(
                "wrong_footprint",
                ["wrong_footprint"],
                [],
                [],
                f"{ref} ({net.parts[ref][0]}) has footprint {changed} instead of {old}.",
                [ref],
            )
            yield Attempt(
                {found[0].path: text},
                truth,
                lambda d, r=ref: set(d.changed) == {r} and not d.moved,
            )
            break


OPS = {
    f.__name__: f
    for f in (
        swapped_signals,
        missing_pullup,
        missing_cc,
        missing_decoupling,
        wrong_divider,
        reversed_diode,
        overvoltage,
        unconnected_pin,
        wrong_pin_order,
        wrong_footprint,
    )
}
_MOVED_IC = {"swapped_signals": (2, 2), "overvoltage": (1, 3)}


def _complete(op: str, truth: Truth, change: NetDiff, before: Netlist) -> Truth | None:
    """Fill in the pins an edit moved, and reject edits that hit more or less than intended."""
    if op not in _MOVED_IC:
        return truth
    least, most = _MOVED_IC[op]
    pins = sorted(f"{r}.{p}" for r, p in change.moved if re.match(r"(?:U|IC)\d", r))
    others = [k for k in change.moved if not re.match(r"(?:U|IC|R|C|L|FB|TP|D)\d", k[0])]
    if not least <= len(pins) <= most or others or len(change.moved) > 8:
        return None
    nets = sorted({before.pins[tuple(p.split(".", 1))] for p in pins} | set(truth.nets))
    if op == "swapped_signals" and (len(nets) != 2 or len(_refs(pins)) != 1):
        return None
    return truth.model_copy(update={"refs": _refs(pins), "pins": pins, "nets": nets})


def _between(point: Point, a: Point, b: Point) -> bool:
    (x, y), (ax, ay), (bx, by) = point, a, b
    level = (bx - ax) * (y - ay) == (by - ay) * (x - ax)
    return level and min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by)


def _label_at(sheets: Sheets, ref: str, number: str) -> tuple[Path, Node]:
    """The label that names a pin's net, on the pin or along its wires."""
    for symbol in sheets.of(ref):
        if number not in symbol.pins:
            continue
        root = sheets.roots[symbol.path]
        wires = [
            [_point(*xy.numbers()) for xy in w.child("pts").children("xy")]
            for w in root.children("wire")
        ]
        joined = {symbol.pins[number]}
        while more := {e for ends in wires if joined & set(ends) for e in ends} - joined:
            joined |= more
        along = [ends for ends in wires if joined & set(ends)]
        for label in root.children(*_LABELS):
            point = _point(*_at(label)[:2])
            if point in joined or any(_between(point, *ends) for ends in along):
                return symbol.path, label
    raise NoSite(f"{ref}.{number} has no label")


def _exchange(sheets: Sheets, ref: str, one: str, two: str) -> tuple[dict[Path, str], str, str]:
    (path, first), (other, second) = (_label_at(sheets, ref, n) for n in (one, two))
    names = first.value(1), second.value(1)
    if path != other or names[0] == names[1]:
        raise NoSite("the labels must differ and share a sheet")
    x, y = first.atoms()[1], second.atoms()[1]
    changes = [(x.start, x.end, quote(names[1])), (y.start, y.end, quote(names[0]))]
    return {path: edit(sheets.texts[path], changes)}, *names


def exchange_pins(sheets: Sheets, net: Netlist, ref: str, one: str, two: str) -> Iterator[Attempt]:
    """Exchange the signals of two pins, one of which cannot do the other's job. Circuits wired
    straight to a pin would stay on it, so nothing but the two pins may move."""
    texts, first, second = _exchange(sheets, ref, one, two)
    truth = _truth(
        "exchange_pins",
        ["pin_capability", "swapped_signals", "wrong_connection"],
        [f"{ref}.{one}", f"{ref}.{two}"],
        [net.pins[ref, one], net.pins[ref, two]],
        f"{first} and {second} are exchanged at {ref}, on pins that lack the function.",
    )
    yield Attempt(
        texts,
        truth,
        lambda d: d.moved == {(ref, one), (ref, two)} and not (d.added or d.removed or d.changed),
    )


def exchange_labels(
    sheets: Sheets, net: Netlist, ref: str, one: str, two: str
) -> Iterator[Attempt]:
    """Exchange the labels of two pins while the circuit of the first stays wired to it."""
    texts, first, second = _exchange(sheets, ref, one, two)
    truth = _truth(
        "exchange_labels",
        ["wrong_connection", "missing_connection", "swapped_signals"],
        [f"{ref}.{one}", f"{ref}.{two}"],
        [net.pins[ref, one], net.pins[ref, two]],
        f"{second} is tied to the circuit of {first} at {ref}.{one}, and {ref}.{two} is left without "
        "a connection.",
    )
    yield Attempt(
        texts,
        truth,
        lambda d: d.moved > {(ref, one), (ref, two)} and not (d.added or d.removed or d.changed),
    )


def other_variant(
    sheets: Sheets, net: Netlist, ref: str, pin: str, value: str
) -> Iterator[Attempt]:
    """Order another variant of the part, whose given pin needs a different connection."""
    symbol = sheets.of(ref)[0]
    old = net.parts[ref][0]
    truth = _truth(
        "other_variant",
        ["wrong_part", "wrong_supply", "wrong_connection", "wrong_value", "missing_part"],
        [f"{ref}.{pin}"],
        [net.pins[ref, pin]],
        f"{ref} is a {value} wired like a {old}; pin {pin} is wrong for this variant.",
    )
    text = edit(sheets.texts[symbol.path], [_set_value(symbol, value)])
    yield Attempt({symbol.path: text}, truth, lambda d: set(d.changed) == {ref} and not d.moved)


CHOSEN = {f.__name__: f for f in (exchange_pins, exchange_labels, other_variant)}


def apply(schematic: Path, op: str, seed: int, workdir: Path, args: Sequence[str] = ()) -> Truth:
    """Write one fault of the given kind into the schematic files and return what it broke."""
    sheets = Sheets(schematic)
    before = netlist(schematic, workdir)
    attempts = list(CHOSEN[op](sheets, before, *args) if args else OPS[op](sheets, before))
    random.Random(seed).shuffle(attempts)
    for attempt in attempts[:40]:
        for path, text in attempt.texts.items():
            path.write_text(text)
        try:
            change = diff(before, netlist(schematic, workdir))
            truth = attempt.check(change) and _complete(op, attempt.truth, change, before)
        except KicadError:
            truth = None
        if truth:
            return truth
        for path in attempt.texts:
            path.write_text(sheets.texts[path])
    raise NoSite(f"no place for {op} in {schematic.name} ({len(attempts)} tried)")
