from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

import numpy as np

from ..machine.shapes import (
    OUTER,
    Shape,
    board_shapes,
    close_pairs,
    copper_layers,
    drawings,
    edges_of,
    fills,
    on_layers,
)
from ..models import Design, Location
from . import names
from .circuit import Circuit

# IPC-2221 table 6-1 in mm, as docs/CHECKS.md cites it: up to these volts, columns B1, B2 and A6.
TABLE = (
    (15, 0.05, 0.1, 0.13), (30, 0.05, 0.1, 0.25), (50, 0.1, 0.64, 0.4), (100, 0.1, 0.64, 0.5),
    (150, 0.2, 0.64, 0.8), (170, 0.2, 1.25, 0.8), (250, 0.2, 1.25, 0.8), (300, 0.2, 1.25, 0.8),
    (500, 0.25, 2.5, 1.5),
)  # fmt: skip
PER_VOLT = (0.0025, 0.005, 0.00305)
INNER, OUTSIDE, LEAD = 0, 1, 2
COLUMN = ("inner layers (B1)", "outer layers without coating (B2)", "bare component leads (A6)")
# Up to here the table asks for no more than ordinary boards have, so nothing is reported.
LOW_VOLTS = 30.0
# KiCad lets 0.0005 mm pass.
SLACK = 1e-3
MAINS_RMS = 85
# Half a thin track and the router's grid, for the way out of a pad.
LANE = 0.15

_NUMBER = re.compile(
    r"(?P<sign>[+-]?)(?P<whole>\d+)(?:[.P](?P<dec>\d+))?(?P<kilo>K?)V(?P<frac>\d{1,2})?(?P<kind>AC|DC)?"
)
_LINE = {"L", "L1", "LINE", "LIVE", "PHASE", "HOT"}
_NEUTRAL = {"N", "NEUTRAL"}
_AC_WORDS = _LINE | _NEUTRAL | {"MAINS", "AC", "HVAC"}
_WORDS = _AC_WORDS | {
    "HV", "HVDC", "DC", "BUS", "VBUS", "LINK", "RAIL", "SUPPLY", "IN", "OUT", "FUSED", "SW", "SWITCHED",
    "LOAD", "BAT", "BATT", "BATTERY", "VBAT", "VIN", "VOUT",
}  # fmt: skip
_MAINS_VOLTS = {100, 110, 115, 120, 220, 230, 240}


@dataclass(frozen=True)
class Level:
    """Volts against ground; the peak for AC. `volts` is None on mains of unknown voltage."""

    volts: float | None
    ac: bool = False
    mains: bool = False


def wanted(volts: float, column: int) -> float:
    """The least gap in mm of the table for this voltage between two conductors."""
    volts = abs(volts)
    for limit, *gaps in TABLE:
        if volts <= limit:
            return gaps[column]
    return round(TABLE[-1][1 + column] + (volts - TABLE[-1][0]) * PER_VOLT[column], 4)


def allowed(gap: float, column: int) -> float:
    """The highest voltage for which the table asks for no more than this gap; 0 if there is none."""
    if gap >= TABLE[-1][1 + column]:
        return TABLE[-1][0] + (gap - TABLE[-1][1 + column]) / PER_VOLT[column]
    return max((limit for limit, *gaps in TABLE if gaps[column] <= gap + SLACK), default=0.0)


def _words(net: str) -> list[str]:
    return [t for t in re.split(r"[_\s:\-](?=\w)", names.leaf(net).upper()) if t]


def _named(net: str) -> tuple[float | None, bool, bool]:
    """Volts, AC and mains, as far as the whole name says nothing else."""
    if names.is_auto(net) or names.is_ground(net):
        return None, False, False
    found, volts, signed, direct = _words(net), set(), False, False
    ac = bool(set(found) & {"AC", "HVAC", "MAINS"})
    for word in found:
        if match := _NUMBER.fullmatch(word):
            value = float(f"{match['whole']}.{match['dec'] or match['frac'] or 0}")
            value *= 1000 if match["kilo"] else 1
            volts.add(-value if match["sign"] == "-" else value)
            signed, ac = signed or bool(match["sign"]), ac or match["kind"] == "AC"
            direct |= match["kind"] == "DC"
        elif word not in _WORDS:
            return None, False, False
    # A leading minus was taken for a separator.
    if names.leaf(net).startswith("-"):
        volts, signed = {-abs(v) for v in volts}, True
    value = volts.pop() if len(volts) == 1 else None
    bare = found == [f"{value:g}V"] if value else False
    direct |= bool(set(found) & {"DC", "HVDC"})
    ac |= bare and not signed and value in _MAINS_VOLTS
    ac = ac and not direct
    mains = ac and ("MAINS" in found or value is not None and abs(value) >= MAINS_RMS)
    return value, ac, mains


def _mains_pair(nets: list[str]) -> set[str]:
    """Nets named as line and neutral. Single letters count only beside a protective earth."""
    line, neutral = set(), set()
    earth = any(set(_words(n)) & {"PE", "EARTH"} for n in nets)
    for net in nets:
        words = set(_words(net))
        if not words or names.is_auto(net) or words - _AC_WORDS - {"IN", "OUT", "FUSED", "SW", "SWITCHED"}:
            continue
        if not words & {"AC", "LIVE", "NEUTRAL", "MAINS"} and not earth:
            continue
        if words & _LINE:
            line.add(net)
        elif words & _NEUTRAL:
            neutral.add(net)
    return line | neutral if line and neutral else set()


def levels(circuit: Circuit) -> dict[str, Level]:
    """What is known of each net: the plan first, then the supply checks, then the name alone."""
    design = circuit.design
    nets = sorted({n.name for n in design.nets} | set(circuit.net_names)
                  | {p.net for p in (design.board.pads if design.board else []) if p.net})  # fmt: skip
    stated = {n.name: n.volts for n in design.nets if n.volts is not None}
    pair, found = _mains_pair(nets), {}
    for net in nets:
        named, ac, mains = _named(net)
        volts = stated.get(net)
        if volts is None:
            volts = circuit.volts(net)
        if volts is None:
            volts = named
        ac, mains = ac or net in pair, mains or net in pair
        if ac and volts is not None:
            mains |= abs(volts) >= MAINS_RMS
            volts = abs(volts) * math.sqrt(2)
        if volts is not None or mains:
            found[net] = Level(volts, ac, mains)
    return found


def between(a: Level, b: Level) -> float | None:
    """The highest voltage between two nets."""
    if a.volts is None or b.volts is None:
        return None
    if a.ac and b.ac:
        return max(a.volts, b.volts)
    if a.ac or b.ac:
        return abs(a.volts) + abs(b.volts)
    return abs(a.volts - b.volts)


def net_gaps(design: Design) -> dict[str, float]:
    """The room in mm that nets of a known high voltage need from all others on an outer layer."""
    known = levels(Circuit(design, {}))
    if max((abs(x.volts or 0) for x in known.values()), default=0) <= LOW_VOLTS / 2:
        return {}
    found: dict[str, float] = {}
    for net, level in known.items():
        for other, far in known.items():
            volts = between(level, far) if net != other else None
            if volts is None or volts <= LOW_VOLTS or abs(level.volts) < abs(far.volts):
                continue
            found[net] = max(found.get(net, 0), wanted(volts, OUTSIDE))
    return found


def _own_pads(design: Design, gaps: dict[str, float]) -> Iterator[tuple[Shape, Shape, float]]:
    """Pads of these nets with each pad of another net on the same part that is nearer than wanted."""
    refs = {p.ref for p in design.board.pads if p.net in gaps}
    pads = [s for s in board_shapes(design) if s.kind == "pad" and s.ref in refs]
    reach = max(gaps.values(), default=0)
    for i, j, gap in close_pairs(pads, reach, lambda a, b: a.ref == b.ref and a.net != b.net):
        for pad, other in ((pads[i], pads[j]), (pads[j], pads[i])):
            if gap < gaps.get(pad.net, 0):
                yield pad, other, gap


def class_gaps(design: Design) -> dict[str, float]:
    """`net_gaps` as KiCad can take them: no more than the parts on the net leave between their pads."""
    gaps = net_gaps(design)
    for pad, _, gap in _own_pads(design, gaps) if gaps else ():
        gaps[pad.net] = min(gaps[pad.net], max(0.0, math.floor(gap * 1000) / 1000))
    return gaps


def search_gaps(design: Design, more: dict[str, float] | None = None) -> dict[tuple[str, str], float]:
    """`net_gaps` as the router takes them: ("", net), and less at pads that would shut in a neighbour.

    `more` gives nets that want room for another reason.
    """
    gaps = net_gaps(design)
    for net, gap in (more or {}).items():
        gaps[net] = max(gap, gaps.get(net, 0))
    found = {("", net): gap for net, gap in gaps.items()}
    for pad, other, _ in _own_pads(design, gaps) if gaps else ():
        centre = np.array([other.at])
        way = _nearest(centre, np.array(edges_of(pad.points), float))[0] - pad.radius - LANE
        if way < gaps[pad.net]:
            key = (pad.ref, pad.pin)
            found[key] = round(float(max(0.0, min(way, found.get(key, way)))), 3)
    return found


@dataclass(frozen=True)
class Tight:
    """The worst place between two nets, relative to what the table asks for."""

    nets: tuple[str, str]
    volts: float
    gap: float
    wanted: float
    column: int
    layers: tuple[str, ...]
    shapes: tuple[Shape, Shape]
    count: int = 1

    def places(self) -> list[Location]:
        x, y = midpoint(*self.shapes)
        return [Location(ref=s.ref, pin=s.pin or None, net=s.net, x=x, y=y) for s in self.shapes]


def _nearest(points: np.ndarray, edges: np.ndarray):
    """The least distance from any point to any edge, with both ends of it."""
    a, d = edges[:, :2], edges[:, 2:] - edges[:, :2]
    size = np.maximum((d**2).sum(1), 1e-18)
    t = np.clip(((points[:, None] - a) * d).sum(2) / size, 0, 1)
    ends = a + t[..., None] * d
    far = np.hypot(*np.moveaxis(points[:, None] - ends, 2, 0))
    i, j = np.unravel_index(far.argmin(), far.shape)
    return far[i, j], points[i], ends[i, j]


def _ends(a: Shape, b: Shape) -> tuple[np.ndarray, np.ndarray]:
    """The points on the edges of two separate shapes where they are nearest."""
    one, two = (np.array(edges_of(s.points), float) for s in (a, b))
    found = [_nearest(one[:, :2], two), _nearest(one[:, 2:], two)]
    found += [(d, q, p) for d, p, q in (_nearest(two[:, :2], one), _nearest(two[:, 2:], one))]
    far, p, q = min(found, key=lambda x: x[0])
    way = (q - p) / far if far > 1e-9 else np.zeros(2)
    return p + a.radius * way, q - b.radius * way


def midpoint(a: Shape, b: Shape) -> tuple[float, float]:
    p, q = _ends(a, b)
    return round(float(p[0] + q[0]) / 2, 3), round(float(p[1] + q[1]) / 2, 3)


def _in_own_pad(copper: Shape, pad: Shape, pads: dict[tuple, list[Shape]]) -> bool:
    """Whether the nearest copper is on a pad of the same part, whose gap is judged by itself."""
    if pad.kind != "pad" or copper.kind == "pad":
        return False
    mates = [s for s in pads.get((pad.ref, copper.net), []) if s.layers & copper.layers & pad.layers]
    if not mates:
        return False
    spot = Shape("spot", None, (tuple(map(float, _ends(copper, pad)[0])),), 0.0, copper.layers)
    return any(close_pairs([spot, s], SLACK) for s in mates)


def _column(a: Shape, b: Shape, shared: frozenset[str]) -> int:
    if not shared & set(OUTER):
        return INNER
    return LEAD if a.kind == b.kind == "pad" and a.ref == b.ref else OUTSIDE


def _copper(design: Design) -> list[Shape]:
    board, stack = design.board, copper_layers(design.board)
    shapes = [s for s in board_shapes(design) + drawings(design) + fills(board) if s.kind != "hole"]
    # An area without saved copper reaches as far as its outline.
    return shapes + [
        Shape("area", z.net, tuple(map(tuple, z.polygon)), 0.0, frozenset([name]), index=i, at=tuple(z.polygon[0]))
        for i, z in enumerate(board.zones)
        if z.net and not z.keepout and len(z.polygon) > 2
        for name in sorted(on_layers(z.layers, stack)) if not z.filled.get(name)
    ]  # fmt: skip


def _pads(shapes: list[Shape]) -> dict[tuple, list[Shape]]:
    found: dict[tuple, list[Shape]] = {}
    for shape in shapes:
        if shape.kind == "pad":
            found.setdefault((shape.ref, shape.net), []).append(shape)
    return found


def tight_places(design: Design, known: dict[str, Level]) -> tuple[list[Tight], list[str], list[str]]:
    """Places nearer than the table asks, nets of unknown voltage and unfilled areas beside a high one."""
    high = {n for n, x in known.items() if x.volts is not None and abs(x.volts) > LOW_VOLTS / 2}
    most = max((abs(known[n].volts) for n in high), default=0)
    if most <= LOW_VOLTS / 2 or not design.board:
        return [], [], []
    stack, shapes = copper_layers(design.board), _copper(design)

    def need(a: Shape, b: Shape) -> tuple[float, float] | None:
        """Volts and wanted gap, with NaN volts if one side is unknown."""
        if a.net == b.net or a.net not in high and b.net not in high:
            return None
        one, two = known.get(a.net), known.get(b.net)
        volts = between(one, two) if one and two else None
        column = _column(a, b, a.layers & b.layers)
        if volts is None:
            rest = max(abs(x.volts or 0) for x in (one, two) if x)
            return (math.nan, wanted(rest, column)) if rest > LOW_VOLTS else None
        return (volts, wanted(volts, column)) if volts > LOW_VOLTS else None

    pads = _pads(shapes)
    tight: dict[tuple[str, str], Tight] = {}
    unknown, unfilled = set(), set()
    reach = wanted(2 * most, OUTSIDE)
    for i, j, gap in close_pairs(shapes, reach, lambda a, b: need(a, b) is not None):
        a, b = shapes[i], shapes[j]
        volts, room = need(a, b)
        if gap >= room - SLACK:
            continue
        if "area" in (a.kind, b.kind):
            unfilled |= {s.net for s in (a, b) if s.kind == "area"}
            continue
        if math.isnan(volts):
            unknown |= {s.net or s.label for s in (a, b) if s.net is None or known.get(s.net, Level(None)).volts is None}
            continue
        # Copper that touches is a short or a net tie, which other checks judge.
        if gap <= 0 or _in_own_pad(a, b, pads) or _in_own_pad(b, a, pads):
            continue
        if a.net > b.net:
            a, b = b, a
        shared = a.layers & b.layers
        column = _column(a, b, shared)
        on = tuple(n for n in stack if n in shared and (column == INNER or n in OUTER))
        old = tight.get((a.net, b.net))
        count = old.count + 1 if old else 1
        new = Tight((a.net, b.net), volts, gap, room, column, on, (a, b), count)
        if old and old.gap / old.wanted <= gap / room:
            new = Tight(*(getattr(old, k) for k in list(old.__dataclass_fields__)[:-1]), count)
        tight[a.net, b.net] = new
    return [tight[k] for k in sorted(tight)], sorted(unknown), sorted(unfilled)


@dataclass(frozen=True)
class Weakest:
    """The place that limits the voltage of some nets most, and an unfilled area beside them."""

    volts: float
    gap: float
    column: int
    shapes: tuple[Shape, Shape]
    unfilled: tuple[str, ...] = ()


def weakest(design: Design, nets: set[str]) -> Weakest | None:
    """The least voltage that the table allows between these nets and all others within 3 mm."""
    shapes = _copper(design)
    pads = _pads(shapes)
    best, unfilled = None, set()
    for i, j, gap in close_pairs(shapes, 3.0, lambda a, b: (a.net in nets) != (b.net in nets)):
        a, b = shapes[i], shapes[j]
        if b.net in nets:
            a, b = b, a
        column = _column(a, b, a.layers & b.layers)
        if b.kind == "area":
            if gap < TABLE[-1][1 + column]:
                unfilled.add(b.net)
            continue
        if gap <= 0 or b.net is None or _in_own_pad(a, b, pads) or _in_own_pad(b, a, pads):
            continue
        volts = allowed(gap, column)
        if best is None or (volts, gap) < (best.volts, best.gap):
            best = Weakest(volts, gap, column, (a, b))
    return replace(best, unfilled=tuple(sorted(unfilled))) if best else None


def mains_nets(known: dict[str, Level]) -> Iterator[str]:
    return (n for n, x in known.items() if x.mains)
