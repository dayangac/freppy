from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from itertools import pairwise
from typing import NamedTuple

from ..ingest.sexpr import atom, atoms, children
from .symbols import SymbolError, blocks_of, describe_symbol, parse_symbol, sources

_RELAY = re.compile(r"([A-B])([12])|([1-4])([124])")
_CONTACT = {"1": "COM", "2": "NC", "4": "NO"}
_GATE = re.compile(r"\b(?:x?n?or|x?nor|n?and)\d?\b", re.IGNORECASE)
_MIXED = re.compile(r"and-n?or|combin|configur|multiple.function|switch|multiplex", re.IGNORECASE)
_LOGIC = ("74xx", "74xGxx", "4xxx")
_OUT = ("output", "tri_state", "open_collector", "open_emitter")


class _Pin(NamedTuple):
    number: str
    name: str
    kind: str
    unit: int
    x: float
    y: float


class _Drawing(NamedTuple):
    pins: tuple[_Pin, ...]
    ink: frozenset


def _numbers(node) -> tuple[float, ...]:
    return tuple(round(float(v), 2) for v in atoms(node))


def _ink(shape) -> list:
    """The strokes of one shape without direction, so that the order of drawing does not count."""
    if shape[0] in ("text", "rectangle"):
        # A rectangle frames the body or the coil and says nothing about a contact.
        return []
    if shape[0] == "polyline":
        points = [_numbers(p) for pts in children(shape, "pts") for p in children(pts, "xy")]
        return [("line", frozenset(pair)) for pair in pairwise(points)]
    keys = ("start", "mid", "end", "center", "radius")
    return [(shape[0], *(_numbers(c) for k in keys for c in children(shape, k)))]


@lru_cache(maxsize=2048)
def _drawing(owner: str) -> _Drawing:
    pins: dict[str, _Pin] = {}
    ink = set()
    units = []
    root = parse_symbol(owner)
    for body in children(root, "symbol"):
        unit, style = (int(n) for n in str(body[1]).rsplit("_", 2)[1:])
        if style == 2:
            continue
        units.append(unit)
        for item in body[2:]:
            if not isinstance(item, list):
                continue
            if item[0] != "pin":
                ink.update((unit, mark) for mark in _ink(item) if mark)
                continue
            number, name = atom(item, "number"), atom(item, "name")
            x, y = _numbers(next(iter(children(item, "at"))))[:2]
            plain = "" if name in ("~", number) else name
            if number:
                pins.setdefault(number, _Pin(number, plain, next(iter(atoms(item)), ""), unit, x, y))
    if max(units, default=0) <= 1:
        ink = {(0, mark) for _, mark in ink}
        pins = {n: p._replace(unit=0) for n, p in pins.items()}
    return _Drawing(tuple(pins.values()), frozenset(ink))


def _by_number(pins: tuple[_Pin, ...]) -> dict[str, str]:
    """Relay contacts by the numbers of EN 50005: 11, 12 and 14 are COM, NC and NO."""
    found = {p.number: _RELAY.fullmatch(p.number) for p in pins}
    if "A1" not in found:
        return {}
    poles = {m[3] for m in found.values() if m and m[3]}
    return {
        n: f"COIL_{n}" if m[1] else _CONTACT[m[4]] + (m[3] if len(poles) > 1 else "")
        for n, m in found.items() if m
    }  # fmt: skip


def _by_drawing(source: str, owner: str) -> dict[str, str]:
    """Names from the symbols of the same library that have the same strokes and pin places."""
    drawn = _drawing(owner)
    library = source.partition(":")[0]
    if not drawn.ink:
        return {}
    votes: dict[tuple, set[str]] = {}
    here = {(p.unit, p.x, p.y): p.number for p in drawn.pins}
    for other in blocks_of(library, owner):
        try:
            seen = _drawing(other)
        except (SymbolError, ValueError):
            continue
        if seen.ink != drawn.ink or {(p.unit, p.x, p.y) for p in seen.pins} != set(here):
            continue
        names = _by_number(seen.pins) if library == "Relay" else {p.number: p.name for p in seen.pins}
        if all(names.get(p.number) for p in seen.pins):
            for p in seen.pins:
                votes.setdefault((p.unit, p.x, p.y), set()).add(names[p.number])
    if any(len(v) > 1 for v in votes.values()):
        return {}
    return {here[at]: next(iter(v)) for at, v in votes.items()}


def _by_function(library: str, text: str, pins: tuple[_Pin, ...]) -> dict[str, str]:
    """Names that the kind of pin, or its place in a plain part, leaves no doubt about."""
    found: dict[str, str] = {}
    units = Counter(p.unit for p in pins if p.kind in _OUT)
    open_ones = [p for p in pins if not p.name and p.kind != "no_connect"]
    for unit in {p.unit for p in open_ones}:
        mine = [p for p in open_ones if p.unit == unit]
        tail = f"_{chr(64 + unit)}" if len(units) > 1 and 0 < unit < 27 else ""
        outs = [p for p in mine if p.kind in _OUT]
        ins = [p for p in mine if p.kind == "input"]
        if len(outs) != 1 or units[unit] != 1 or len(outs) + len(ins) != len(mine):
            continue
        # Which input is which matters only if the inputs of a gate are not alike.
        others = [p for p in pins if p.unit == unit and p.name and p.kind[:5] not in ("power", "no_co")]
        alike = library in _LOGIC and _GATE.search(text) and not _MIXED.search(text)
        if not ins or (not others and (len(ins) == 1 or alike)):
            found[outs[0].number] = f"OUT{tail}"
            found |= {p.number: f"IN{n}{tail}" for n, p in enumerate(ins, 1)}
    pair = [p for p in open_ones if p.kind == "passive"]
    named = {p.name for p in pins}
    if len(pair) == 2 == len(open_ones):
        if {"+", "-"} <= named and library == "Diode_Bridge":
            found |= {p.number: f"AC{n}" for n, p in enumerate(sorted(pair), 1)}
        elif re.search(r"crystal|resonator", text, re.IGNORECASE):
            found |= {p.number: f"X{n}" for n, p in enumerate(sorted(pair), 1)}
        elif library == "Switch":
            found |= {p.number: f"SW{n}" for n, p in enumerate(sorted(pair), 1)}
    return found


def _lone(library: str, name: str, pins: tuple[_Pin, ...]) -> dict[str, str]:
    """The common pin of a changeover switch and the wiper of a trimmer stand alone on one side."""
    found = {}
    trimmer = name.startswith("Device:R_Potentiometer") and "Dual" not in name
    if not trimmer and not (library == "Switch" and re.search(r":SW_(?:Push_|Slide_)?[SD]P\d*[DT]", name)):
        return {}
    for unit in {p.unit for p in pins}:
        mine = [p for p in pins if p.unit == unit and p.name not in ("MP", "SH")]
        sides = {x: [p for p in mine if p.x == x] for x in {p.x for p in mine}}
        if len(sides) != 2 or min(map(len, sides.values())) != 1 or len(mine) < 3:
            continue
        few, many = sorted(sides.values(), key=len)
        tail = f"{unit}" if unit > 0 else ""
        found[few[0].number] = f"WIPER{tail}" if trimmer else f"COM{tail}"
        found |= {p.number: f"{'END' if trimmer else 'THROW'}{p.number}" for p in many if not p.name}
    return found


@lru_cache(maxsize=4096)
def pin_names(source: str, by_drawing_only: bool = False) -> tuple[dict[str, str], list[str]]:
    """Names the library proves for pins it does not name, and the pins that stay unknown."""
    owners = sources()
    library = source.partition(":")[0]
    if source not in owners or library.startswith(("Connector", "Jumper", "Mechanical")):
        return {}, []
    pins = _drawing(owners[source]).pins
    if by_drawing_only:
        return _by_drawing(source, owners[source]), []
    if len(pins) < 3:
        return {}, []
    found = _lone(library, owners[source], pins)
    if library == "Relay":
        found |= _by_number(pins)

    def missing() -> list[str]:
        return [p.number for p in pins if not p.name and p.number not in found and p.kind != "no_connect"]

    if missing():
        found = _by_function(library, describe_symbol(source), pins) | found
    if missing():
        found = _by_drawing(source, owners[source]) | found
    return found, missing()


def listed(numbers: list[str]) -> str:
    shown = [*numbers[:8], *([f"{len(numbers) - 8} more"] if len(numbers) > 8 else [])]
    return f"{', '.join(shown[:-1])} and {shown[-1]}" if len(shown) > 1 else "".join(shown)
