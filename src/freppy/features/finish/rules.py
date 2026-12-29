from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from ...ingest.nets import unescape_net
from ...machine.shapes import OUTER, Shape, copper_layers, drawings
from ...models import Design, Machine
from .model import Strong
from .raw import read_raw

MAX_FILE = 20_000_000
# No sensible rule is larger; a bigger number is a damaged or hostile file.
MAX_MM = 50.0
_LOWEST_PRIORITY = 2**31 - 1
_REGEX = set("^$()[]|+\\")


@dataclass(frozen=True)
class NetRule:
    """What the net classes of a board ask of one net, in mm."""

    clearance: float = 0.2
    width: float = 0.2
    via: float = 0.6
    drill: float = 0.3


@dataclass(frozen=True)
class BoardRules:
    """The board's own limits and net classes. The defaults are KiCad's."""

    clearance: float = 0.0
    width: float = 0.0
    via: float = 0.5
    drill: float = 0.3
    ring: float = 0.1
    hole_gap: float = 0.25
    hole_to_hole: float = 0.25
    edge: float = 0.5
    default: NetRule = NetRule()
    classes: dict[str, tuple[int, dict[str, float]]] = field(default_factory=dict)
    patterns: tuple[tuple[str, str], ...] = ()
    assigned: dict[str, tuple[str, ...]] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    # Areas that forbid vias. The router knows only those that forbid tracks too.
    no_vias: tuple[Shape, ...] = ()
    # Pads, by part and number, whose footprint asks for its own room.
    own_gaps: dict[tuple[str, str], float] = field(default_factory=dict)
    # Places where KiCad refused our copper before.
    avoid: tuple[Shape, ...] = ()
    # The only layer that may get copper. None: all of them.
    side: str | None = None
    # Nets whose current asks for wide tracks.
    strong: dict[str, Strong] = field(default_factory=dict)
    copper_um: float = 35

    def class_names(self, net: str | None) -> list[str]:
        """The classes of a net other than Default, most important first."""
        if not net:
            return []
        found = {c for p, c in self.patterns if p == net or fnmatchcase(net, p)}
        found.update(self.assigned.get(net, ()))
        known = [n for n in found if n in self.classes]
        return sorted(known, key=lambda n: (self.classes[n][0], n))

    def of(self, net: str | None) -> NetRule:
        rule = self.default
        for name in reversed(self.class_names(net)):
            rule = replace(rule, **self.classes[name][1])
        return NetRule(
            clearance=max(rule.clearance, self.clearance),
            width=max(rule.width, self.width),
            via=max(rule.via, self.via, max(rule.drill, self.drill) + 2 * self.ring),
            drill=max(rule.drill, self.drill),
        )

    def gap(self, a: str | None, b: str | None) -> float:
        """KiCad asks for the larger of the two clearances."""
        return max(self.of(a).clearance, self.of(b).clearance)

    def around(self, shape: Shape, net: str | None) -> float:
        """The room that copper of a net has to leave around a shape of another net."""
        own = self.own_gaps.get((shape.ref, shape.pin), 0) if shape.kind == "pad" else 0
        return max(self.gap(shape.net, net), own)

    def machine(self, gap: float, width: float, via: float, drill: float) -> Machine:
        """The limits as the router takes them."""
        drill = max(drill, self.drill)
        ring = max(self.ring, (max(via, self.via) - drill) / 2)
        return Machine(
            name="the rules of this board",
            kind="fab",
            max_layers=1 if self.side else 32,
            copper_um=self.copper_um,
            min_track=max(width, self.width, 0.05),
            min_gap=max(gap, self.clearance, 0.05),
            min_drill=drill,
            min_annular=None,
            min_via_annular=round(ring, 4),
            edge_clearance=self.edge,
            min_hole_gap=self.hole_gap,
        )


def one_side(design: Design, forced: bool = False) -> str | None:
    """The side that has all the copper. None if both have some, or none has tracks or areas yet.

    With `forced`, the board is made with one side, and this names the likeliest.
    """
    board = design.board
    names = copper_layers(board)
    laid = Counter(t.layer for t in board.tracks)
    laid.update(n for z in board.zones if z.net and not z.keepout for n in z.layers)
    laid.update(n for s in drawings(design) for n in s.layers)
    pads = Counter(n for p in board.pads if not p.drill for n in p.layers if n in names)
    if forced:
        return max(OUTER, key=lambda n: (laid[n], pads[n], n == OUTER[-1]))
    sides = [n for n in OUTER if laid[n] or pads[n]]
    if len(names) != 2 or board.vias or not board.tracks or len(sides) != 1:
        return None
    return sides[0]


_LIMITS = {
    "clearance": "min_clearance",
    "width": "min_track_width",
    "via": "min_via_diameter",
    "drill": "min_through_hole_diameter",
    "ring": "min_via_annular_width",
    "hole_gap": "min_hole_clearance",
    "hole_to_hole": "min_hole_to_hole",
    "edge": "min_copper_edge_clearance",
}
_CLASS = {
    "clearance": "clearance",
    "width": "track_width",
    "via": "via_diameter",
    "drill": "via_drill",
}


def _numbers(found: Any, names: dict[str, str]) -> dict[str, float]:
    if not isinstance(found, dict):
        return {}
    out = {}
    for ours, theirs in names.items():
        value = found.get(theirs)
        number = isinstance(value, int | float) and not isinstance(value, bool)
        if number and math.isfinite(value) and 0 <= value <= MAX_MM:
            out[ours] = round(float(value), 6)
    return out


def _dicts(found: Any) -> list[dict]:
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _table(found: Any) -> dict:
    return found if isinstance(found, dict) else {}


def read_rules(board: Path) -> BoardRules:
    """The rules in the project file beside a board. Without one, KiCad's defaults."""
    project = board.with_suffix(".kicad_pro")
    raw = read_raw(board.read_bytes().decode("utf-8", errors="surrogateescape"))
    shut = tuple(Shape("keepout", None, tuple(p), 0.0, on) for on, p in raw.no_vias)
    notes = []
    if board.with_suffix(".kicad_dru").is_file():
        notes.append("The board has custom rules. Only KiCad's check knows them.")
    if not project.is_file():
        notes.append("There is no project file beside the board, so KiCad's default rules count.")
        return BoardRules(notes=tuple(notes), no_vias=shut, own_gaps=raw.own_gaps)
    if project.stat().st_size > MAX_FILE:
        raise ValueError(f"{project.name} is too large")
    try:
        root = _table(json.loads(project.read_bytes()))
    except (ValueError, RecursionError):
        raise ValueError(f"{project.name} is not a readable KiCad project file") from None
    settings = _table(_table(root.get("board")).get("design_settings"))
    limits = _numbers(settings.get("rules"), _LIMITS)
    nets = _table(root.get("net_settings"))
    default, classes = NetRule(), {}
    patterns: list[tuple[str, str]] = []
    assigned: dict[str, tuple[str, ...]] = {}
    for one in _dicts(nets.get("classes")):
        name, values = str(one.get("name")), _numbers(one, _CLASS)
        # Zero or nothing in a class means "as in Default".
        values = {k: v for k, v in values.items() if v > 0}
        if name == "Default":
            default = replace(default, **values)
            continue
        rank = one.get("priority")
        classes[name] = (rank if isinstance(rank, int) else _LOWEST_PRIORITY, values)
        for net in one.get("nets") or []:
            if isinstance(net, str):
                patterns.append((unescape_net(net) or net, name))
    odd = []
    for one in _dicts(nets.get("netclass_patterns")):
        pattern, name = one.get("pattern"), one.get("netclass")
        if isinstance(pattern, str) and isinstance(name, str):
            pattern = unescape_net(pattern) or pattern
            patterns.append((pattern, name))
            if _REGEX & set(pattern.lstrip("+")) and "*" in pattern:
                odd.append(pattern)
    if odd:
        notes.append(f"These net class patterns may mean more to KiCad: {', '.join(odd[:5])}")
    for net, names in _table(nets.get("netclass_assignments")).items():
        names = [names] if isinstance(names, str) else names
        if isinstance(names, list):
            assigned[unescape_net(net) or net] = tuple(n for n in names if isinstance(n, str))
    return BoardRules(
        **limits, default=default, classes=classes, patterns=tuple(patterns),
        assigned=assigned, notes=tuple(notes), no_vias=shut, own_gaps=raw.own_gaps,
    )  # fmt: skip
