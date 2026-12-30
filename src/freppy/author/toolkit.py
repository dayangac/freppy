from __future__ import annotations

import asyncio
import importlib
import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import Field

from ..checks.spacing import net_gaps
from ..machine import edge_limit
from ..models import Design, Finding, Machine, Model, Pad, PartFacts, Placement
from .edge import corner_depth, depth, loop_of
from .plan import (
    Plan,
    PlanPart,
    box,
    design_part,
    leaded,
    load_contacts,
    netlist_design,
    resolve_pin,
)
from .schemas import Idea, Rule


class Variant(Model):
    """One point of the search: an idea and the numbers that local search may change."""

    idea: int = 0
    seed: int = 0
    slack: float = 1
    spacing: float = 0.25
    width: float
    height: float
    rotations: dict[str, float] = Field(default_factory=dict)
    bottom: list[str] = Field(default_factory=list)
    # Room in mm around the contacts of relays and other load switches.
    contact_gap: float = 0


class _Late:
    """A sibling module's function, imported on first use and safe to send to a process."""

    def __init__(self, module: str, name: str) -> None:
        self.module, self.name = module, name

    def __call__(self, *args, **kwargs):
        return getattr(importlib.import_module(self.module), self.name)(*args, **kwargs)


def _pairs(design: Design, reach: float):
    shapes = importlib.import_module("freppy.machine.shapes")
    found = shapes.board_shapes(design)
    return found, shapes.close_pairs(found, reach + 1e-9)


def _field_check(design: Design, machine: Machine) -> list[Finding]:
    frep = importlib.import_module("freppy.frep")
    return frep.check_field(frep.from_design(design), gap_limit(machine), edge_limit(machine))


async def _read_sheet(source: str, cache: Path) -> dict[int, str]:
    """The pages of a datasheet that was read before, or nothing. It never downloads."""
    fetch = importlib.import_module("freppy.review.fetch")
    content = await asyncio.to_thread(fetch.cached_pdf, source, cache)
    if not content:
        return {}
    try:
        return await fetch.page_texts(content, cache)
    except (fetch.DatasheetError, OSError, ValueError):
        return {}


def _unjoined(design: Design, machine: Machine) -> list[str]:
    """Nets that the copper as filled leaves in pieces."""
    from ..route.verify import verify

    return sorted({name for name, *_ in verify(design, machine, None, [])[1]})


def _edge_gaps(design: Design) -> list[float]:
    shapes = importlib.import_module("freppy.machine.shapes")
    edges = shapes.outline_edges(design.board)
    copper = [s for s in shapes.board_shapes(design) if s.kind in ("track", "via")]
    return shapes.edge_distances(copper, edges) if len(edges) else []


def _circuit_check(design: Design, facts: dict[str, PartFacts]) -> list[Finding]:
    return importlib.import_module("freppy.checks").run_checks(design, facts)


# How far a connector's mouth may sit inside the board edge.
MOUTH_GAP = 0.1


def edge_room(machine: Machine) -> float:
    return max(edge_limit(machine), 0.1)


def gap_limit(machine: Machine) -> float:
    return max(machine.min_gap, machine.tool_diameter or 0)


def make_program(plan: Plan, idea: Idea, variant: Variant, machine: Machine):
    frep = importlib.import_module("freppy.frep")
    return frep.BoardProgram.model_validate(program_data(plan, idea, variant, machine))


@dataclass(frozen=True)
class Toolkit:
    """Every sibling module the author uses. Replace any of them; all must be picklable."""

    search_symbols: Callable[..., Any] = field(
        default=_Late("freppy.author.symbols", "search_symbols")
    )
    load_symbol: Callable[..., Any] = field(default=_Late("freppy.author.symbols", "load_symbol"))
    pin_names: Callable[..., Any] = field(default=_Late("freppy.author.pinnames", "pin_names"))
    search_parts: Callable[..., Any] = field(default=_Late("freppy.parts", "search_parts"))
    load_part: Callable[..., Any] = field(default=_Late("freppy.parts", "load_part"))
    make_program: Callable[..., Any] = make_program
    solve: Callable[..., Design] = field(default=_Late("freppy.frep", "solve"))
    route: Callable[..., Any] = field(default=_Late("freppy.route", "route"))
    machine_check: Callable[..., list[Finding]] = field(
        default=_Late("freppy.machine", "check_machine")
    )
    with_layers: Callable[..., Machine] = field(default=_Late("freppy.machine", "with_layers"))
    field_check: Callable[..., list[Finding]] = _field_check
    circuit_check: Callable[..., list[Finding]] = _circuit_check
    gather_facts: Callable[..., Any] = field(default=_Late("freppy.review", "gather_facts"))
    facts_notes: Callable[..., list[str]] = field(default=_Late("freppy.review", "facts_notes"))
    read_sheet: Callable[..., Any] = _read_sheet
    find_mouth: Callable[..., Any] = field(default=_Late("freppy.author.mouth", "find_mouth"))
    find_gaps: Callable[..., dict] = field(default=_Late("freppy.author.gaps", "find_gaps"))
    silkscreen: Callable[..., list] = field(default=_Late("freppy.export", "silkscreen"))
    fill: Callable[..., Design] = field(default=_Late("freppy.author.filled", "fill"))
    unjoined: Callable[..., list[str]] = _unjoined
    pairs: Callable[..., Any] = _pairs
    edge_gaps: Callable[..., list[float]] = _edge_gaps


def _reach(part: PlanPart, x: float, y: float) -> float:
    """Shortest way from a point on the part to the edge of its courtyard."""
    x0, y0, x1, y1 = box(part)
    return max(0.0, min(x - x0, x1 - x, y - y0, y1 - y))


def _anchor(plan: Plan, item: str) -> tuple[str, float]:
    index = {p.ref: p for p in plan.parts}
    ref, dot, _ = item.partition(".")
    part = index[ref]
    if not dot:
        x0, y0, x1, y1 = box(part)
        return ref, _reach(part, (x0 + x1) / 2, (y0 + y1) / 2)
    pin = resolve_pin(index, item)[0][0][1]
    pad = next(p for p in part.shape.pads if p.number == pin)
    return f"{ref}.{pin}", _reach(part, pad.x, pad.y)


def _pad_data(pad: Pad, name: str, cx: float, cy: float) -> dict:
    known = ("rect", "circle", "oval", "roundrect", *(("trapezoid", "custom") if pad.polygons else ()))
    return {
        "pin": name,
        "x": pad.x - cx,
        "y": pad.y - cy,
        "width": pad.width,
        "height": pad.height,
        "rotation": pad.rotation,
        "shape": pad.shape if pad.shape in known else "rect",
        "corner": pad.corner,
        "drill": pad.drill,
        "drill_height": pad.drill_height,
        "drill_offset": pad.drill_offset,
        "plated": pad.plated,
        "polygons": pad.polygons,
    }


_TURNS = ("bottom", "right", "top", "left")


def _facing(part: PlanPart, idea: Idea, variant: Variant, back: bool) -> tuple[str, float] | None:
    """The edge a sideways connector faces, and the rotation that turns its mouth there."""
    if part.mouth is None or part.mouth.side is None:
        return None
    rules = [r for r in idea.rules if part.ref in r.items and r.kind in ("edge", "corner")]
    if not rules:
        return None
    # Rules from the description come first. In a corner either edge will do.
    options = rules[0].edge.split("-")
    edge = options[variant.seed % len(options)]
    side = part.mouth.side
    if back:
        side = {"top": "bottom", "bottom": "top"}.get(side, side)
    return edge, float((_TURNS.index(edge) - _TURNS.index(side)) % 4 * 90)


def on_back(plan: Plan, idea: Idea, variant: Variant, machine: Machine) -> set[str]:
    """The parts that go on the far side of the board."""
    if machine.max_layers > 1:
        return set(variant.bottom) | {i for r in idea.rules if r.kind == "bottom" for i in r.items}
    # On one copper layer the leads of a through-hole part are soldered where the tracks are.
    if not machine.plated_holes and any(not leaded(p) for p in plan.parts):
        return {p.ref for p in plan.parts if leaded(p)}
    return set()


def facing_edges(plan: Plan, idea: Idea, variant: Variant, machine: Machine) -> dict[str, str]:
    """The board edge that each sideways connector faces in this variant."""
    back = on_back(plan, idea, variant, machine)
    found = {p.ref: _facing(p, idea, variant, p.ref in back) for p in plan.parts}
    fixed = {i for r in idea.rules if r.kind == "fixed" for i in r.items}
    return {ref: f[0] for ref, f in found.items() if f and ref not in fixed}


def _cut(outline: list, part: PlanPart, cx: float, cy: float) -> list:
    """The outline without what hangs over the board edge in front of a connector's mouth."""
    side, line = part.mouth.side, part.mouth.line
    axis = 0 if side in ("left", "right") else 1
    line -= (cx, cy)[axis]
    limit = min if side in ("right", "bottom") else max
    return [
        (limit(x, line), y) if axis == 0 else (x, limit(y, line)) for x, y in outline
    ]  # fmt: skip


def _keeps_order(plan: Plan, idea: Idea, rule: Rule, before: list[list[str]]) -> bool:
    """Whether a row must read as it was listed: equal parts, demanded, and nothing against it."""
    ends = {"left", "right"} if rule.kind == "row" else {"top", "bottom"}
    held = {
        i for r in idea.rules if r.kind == "fixed" or ends & set(r.edge.split("-")) for i in r.items
    }
    equal = len({plan.part(i).source for i in rule.items}) == 1
    clash = any(len(set(rule.items) & set(line)) > 1 for line in before)
    return rule.must and equal and not clash and not held & set(rule.items)


def program_data(plan: Plan, idea: Idea, variant: Variant, machine: Machine) -> dict:
    """The BoardProgram for one variant. Part origins are moved to their body centres."""
    parts, sides = [], on_back(plan, idea, variant, machine)
    hug = plan.outline.margin if plan.outline.shape == "fit" else 0.0
    loop = None if plan.outline.shape == "fit" else loop_of(plan.outline)
    constraints: list[dict] = []
    facing = {
        p.ref: f for p in plan.parts if (f := _facing(p, idea, variant, p.ref in sides))
    }
    for part in plan.parts:
        x0, y0, x1, y1 = box(part)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        pads = [
            _pad_data(p, p.number, cx, cy)
            for p in part.shape.pads
            if p.drill or any(name.endswith(".Cu") for name in p.layers)
        ]
        outline = [(x - cx, y - cy) for x, y in part.shape.courtyard]
        outline = outline if len(outline) > 2 else []
        turn = variant.rotations.get(part.ref)
        if part.ref in facing:
            turn = facing[part.ref][1]
            if not outline:
                w, h = (x1 - x0) / 2, (y1 - y0) / 2
                outline = [(-w, -h), (w, -h), (w, h), (-w, h)]
            outline = _cut(outline, part, cx, cy)
        parts.append(
            {
                "ref": part.ref,
                "value": part.value,
                "footprint": part.shape.name,
                "pads": pads,
                "body": None if outline else (x1 - x0, y1 - y0),
                "courtyard": outline,
                "rotations": [0, 90, 180, 270] if turn is None else [turn],
            }
        )
    # Parts along one curved edge need room beside each other, not only for themselves.
    row: dict[str, float] = {}
    at_edge = {
        (i, s) for r in idea.rules if r.kind in ("edge", "corner")
        for i in r.items for s in r.edge.split("-")
    }  # fmt: skip
    for part, side in sorted(at_edge) if loop else ():
        x0, y0, x1, y1 = box(plan.part(part))
        row[side] = row.get(side, 0) + max(x1 - x0, y1 - y0) + variant.spacing
    lines: dict[str, list[list[str]]] = {"row": [], "column": []}
    for rule in idea.rules:
        scale = 1 if rule.must else variant.slack
        if rule.kind == "near":
            (a, ra), (b, rb) = (_anchor(plan, i) for i in rule.items)
            within = ra + rb + variant.spacing + max(rule.distance, 0.3) * scale
            constraints.append({"kind": "near", "a": a, "b": b, "within": within})
        elif rule.kind in ("edge", "corner"):
            loose = max(rule.distance, edge_room(machine) + 0.5) * max(scale, 1)
            for i in rule.items:
                x0, y0, x1, y1 = box(plan.part(i))
                for side in rule.edge.split("-"):
                    mouth = facing.get(i, ("",))[0] == side
                    wide = row[side] if loop and not mouth else max(x1 - x0, y1 - y0)
                    if mouth:
                        wide = y1 - y0 if plan.part(i).mouth.side in ("left", "right") else x1 - x0
                    within = MOUTH_GAP if mouth else loose
                    # A curved or slanted edge leaves room for the part only further in.
                    if loop:
                        away = corner_depth(loop, rule.edge) if rule.kind == "corner" else 0
                        # Half as wide again, so that the neighbours leave it some choice.
                        within += max(depth(loop, side, 1.5 * wide), away)
                    constraints.append({"kind": "edge", "part": i, "edge": side, "within": within})
        elif rule.kind in ("row", "column"):
            ordered = _keeps_order(plan, idea, rule, lines[rule.kind])
            lines[rule.kind] += [rule.items] if ordered else []
            constraints.append(
                {"kind": "align", "parts": rule.items, "along": rule.kind, "ordered": ordered}
            )
        elif rule.kind == "group":
            sizes = [box(plan.part(i)) for i in rule.items]
            area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in sizes)
            longest = sorted((max(x1 - x0, y1 - y0) for x0, y0, x1, y1 in sizes), reverse=True)
            reach = max(math.sqrt(2 * area), sum(longest[:2]) / 2 + variant.spacing)
            within = reach + max(rule.distance, 1) * scale
            constraints.append({"kind": "group", "parts": rule.items, "within": within})
        elif rule.kind == "apart":
            constraints.append(
                {"kind": "keep_apart", "a": rule.items[0], "b": rule.items[1],
                 "distance": rule.distance if rule.must else rule.distance / max(scale, 0.5)}
            )  # fmt: skip
        elif rule.kind == "fixed":
            constraints.append(
                {"kind": "fixed", "part": rule.items[0], "x": rule.x - hug, "y": rule.y - hug,
                 "rotation": variant.rotations.get(rule.items[0], 0)}
            )  # fmt: skip
    constraints += [
        {"kind": "side", "part": ref, "side": "bottom"} for ref in sorted(sides)
    ]
    constraints += _voltage_room(plan) + _contact_room(plan, variant.contact_gap)
    return {
        "name": plan.title or "board",
        "outline": loop if loop and (len(loop) > 4 or plan.outline.shape != "rect")
        else {"width": variant.width - 2 * hug, "height": variant.height - 2 * hug},
        "parts": parts,
        "nets": {name: [f"{r}.{p}" for r, p in pins] for name, pins in plan.nets.items()},
        "constraints": constraints,
        "clearance": gap_limit(machine),
        "edge_clearance": round(max(0.0, edge_room(machine) - hug), 4),
        "spacing": variant.spacing,
        "seed": variant.seed,
        "starts": 8,
    }


def _voltage_room(plan: Plan) -> list[dict]:
    """Parts on a high voltage keep its gap from the parts on other nets."""
    gaps = net_gaps(netlist_design(plan))
    if not gaps:
        return []
    nets = {p.ref: set() for p in plan.parts}
    for net, pins in plan.nets.items():
        for ref, _ in pins:
            nets[ref].add(net)
    found = []
    for a, b in itertools.combinations(sorted(nets), 2):
        room = max(
            (gaps[n] for one, two in ((a, b), (b, a)) for n in nets[one] & gaps.keys() if nets[two] - {n}),
            default=0,
        )
        if room:
            found.append({"kind": "keep_apart", "a": a, "b": b, "distance": room})
    return found


def _contact_room(plan: Plan, gap: float) -> list[dict]:
    """Parts that only carry switched contacts, such as their terminals, keep away from all other parts."""
    if not gap:
        return []
    nets = {p.ref: set() for p in plan.parts}
    for net, pins in plan.nets.items():
        for ref, _ in pins:
            nets[ref].add(net)
    switched = load_contacts(plan)
    every = set().union(*switched.values())
    return [
        {"kind": "keep_apart", "a": a, "b": b, "distance": gap}
        for a, b in itertools.combinations(sorted(nets), 2)
        for one, two in [(a, b) if nets[a] and nets[a] <= every else (b, a)]
        if nets[one] and nets[one] <= every and not nets[one] & nets[two]
    ]


_FLIP = {"F": "B", "B": "F"}


def place_pads(part: PlanPart, at: Placement, owner: dict[tuple[str, str], str]) -> list[Pad]:
    """The part's own pads in board coordinates, as KiCad places them."""
    back = at.side == "bottom"
    a = math.radians(at.rotation)
    flip = -1 if back else 1
    placed = []
    for pad in part.shape.pads:
        x, y = pad.x, flip * pad.y
        turn = -pad.rotation if back else pad.rotation
        placed.append(
            pad.model_copy(
                update={
                    "ref": part.ref,
                    "net": owner.get((part.ref, pad.number)),
                    "x": round(at.x + x * math.cos(a) + y * math.sin(a), 6),
                    "y": round(at.y + y * math.cos(a) - x * math.sin(a), 6),
                    "rotation": round((at.rotation + turn) % 360, 6),
                    "polygons": [[(px, flip * py) for px, py in loop] for loop in pad.polygons],
                    "drill_offset": (pad.drill_offset[0], flip * pad.drill_offset[1]),
                    "layers": [_turn_over(n) for n in pad.layers] if back else list(pad.layers),
                }
            )
        )
    return placed


def with_pads(plan: Plan, design: Design) -> Design:
    """The board with its pads where its parts now are."""
    owner = plan.net_of()
    pads = [q for p in plan.parts for q in place_pads(p, design.part(p.ref).placement, owner)]
    return design.model_copy(update={"board": design.board.model_copy(update={"pads": pads})})


def _turn_over(layer: str) -> str:
    side, dot, rest = layer.partition(".")
    return f"{_FLIP.get(side, side)}{dot}{rest}"


def realise(plan: Plan, solved: Design) -> Design:
    """The solved placement with the real footprints, pin names and the declared nets."""
    owner = plan.net_of()
    parts, pads = [], []
    for part in plan.parts:
        at = solved.part(part.ref).placement
        x0, y0, x1, y1 = box(part)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if at.side == "bottom":
            cy = -cy
        a = math.radians(at.rotation)
        origin = Placement(
            x=round(at.x - cx * math.cos(a) - cy * math.sin(a), 6),
            y=round(at.y - cy * math.cos(a) + cx * math.sin(a), 6),
            rotation=at.rotation,
            side=at.side,
        )
        placed = design_part(part, owner)
        placed.placement = origin
        placed.footprint = part.source if ":" in part.source else part.shape.name
        parts.append(placed)
        pads += place_pads(part, origin, owner)
    return solved.model_copy(
        update={
            "name": plan.title or "board",
            "source": "author",
            "parts": parts,
            "nets": netlist_design(plan).nets,
            "board": solved.board.model_copy(update={"pads": pads}),
        }
    )
