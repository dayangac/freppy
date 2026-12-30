from __future__ import annotations

import difflib
import math
import re
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from ..checks.circuit import Circuit
from ..checks.contacts import contact_nets
from ..models import (
    Design,
    Machine,
    Model,
    Net,
    Node,
    Outline,
    Pad,
    Part,
    PartFacts,
    PartShape,
    Pin,
)
from .blocks import PlacedBlock, close, described, inside, port_pins, without
from .mouth import Mouth
from .schemas import Demand, Idea, LayoutReply, NetlistReply, Rule

REF = re.compile(r"[A-Z]{1,4}[1-9]\d{0,2}")
NET = re.compile(r"[A-Za-z0-9_+\-./~]{1,40}")


class PlanPart(Model):
    ref: str
    value: str
    role: str = ""
    source: str
    symbol: str = ""
    shape: PartShape
    pin_types: dict[str, str] = Field(default_factory=dict)
    joined: list[list[str]] = Field(default_factory=list)
    datasheet: str = ""
    mouth: Mouth | None = None
    doubt: str = ""
    stand_in: bool = False
    # Pins whose function neither the library nor its drawing tells.
    unnamed: list[str] = Field(default_factory=list)

    @property
    def numbers(self) -> list[str]:
        """Connectable pads; unnumbered ones are pegs, paste or mask openings."""
        found = [p.number for p in self.shape.pads if p.number and p.plated and _copper(p)]
        return list(dict.fromkeys(found))

    def pin_name(self, number: str) -> str:
        name = self.shape.pin_names.get(number, "").strip()
        return "" if name in ("~", number) else name

    def label(self, number: str) -> str:
        name = self.pin_name(number)
        return f"{number} ({name})" if name else number


class Assumed(Model):
    """A current that nobody stated, taken from the datasheet of the chip that drives the net."""

    amps: float
    ref: str
    page: int
    quote: str = ""


class Wish(Model):
    """A placement demand and the rules that stand for it."""

    text: str
    rules: list[Rule] = Field(default_factory=list)
    unmet: str = ""


class Plan(Model):
    """The circuit and what the board must be, with every name resolved."""

    title: str
    parts: list[PlanPart]
    nets: dict[str, list[tuple[str, str]]] = Field(default_factory=dict)
    no_connect: list[tuple[str, str]] = Field(default_factory=list)
    width: float = 0
    height: float = 0
    size_fixed: bool = False
    size_limit: bool = False
    facts: dict[str, PartFacts] = Field(default_factory=dict)
    currents: dict[str, float] = Field(default_factory=dict)
    volts: dict[str, float] = Field(default_factory=dict)
    assumed: dict[str, Assumed] = Field(default_factory=dict)
    unsaid: list[str] = Field(default_factory=list)
    pours: Literal["wanted", "not wanted", "unstated"] = "unstated"
    outline: Outline = Outline()
    # The largest size the description allows, kept for a later layout with another edge.
    limit: tuple[float, float] | None = None
    blocks: list[PlacedBlock] = Field(default_factory=list)
    wishes: list[Wish] = Field(default_factory=list)

    def space(self) -> float:
        """Board area in mm² for a stated size or edge."""
        from .edge import area_of, loop_of

        if self.outline.shape == "fit":
            return self.width * self.height
        return area_of(loop_of(self.outline))

    def part(self, ref: str) -> PlanPart | None:
        return next((p for p in self.parts if p.ref == ref), None)

    def net_of(self) -> dict[tuple[str, str], str]:
        return {pin: net for net, pins in self.nets.items() for pin in pins}


def _copper(pad: Pad) -> bool:
    return any(name.endswith(".Cu") or name in ("top", "bottom") for name in pad.layers)


def _alternatives(name: str) -> set[str]:
    plain = re.sub(r"~\{([^}]*)\}", r"\1", name.replace("{slash}", "/")).upper()
    return {plain, *(t for t in re.split(r"[/\s,()|]+", plain) if t)}


def resolve_pin(parts: dict[str, PlanPart], text: str) -> tuple[list[tuple[str, str]], str]:
    """Pads meant by `U1.VCC` or `U1.8`, or an error that names the nearest valid choices."""
    ref, dot, pin = text.strip().partition(".")
    part = parts.get(ref)
    if part is None:
        near = difflib.get_close_matches(ref, parts, 3, 0.4) or sorted(parts)[:8]
        return [], f"{text!r}: there is no part {ref!r}. Parts: {', '.join(near)}"
    numbers = part.numbers
    if not dot or not pin:
        return [], f"{text!r}: name a pin of {ref}, one of {_pins(part)}"
    if pin in numbers:
        return [(ref, pin)], ""
    wanted = pin.upper()
    exact = [n for n in numbers if part.pin_name(n).upper() == wanted]
    if exact:
        return [(ref, n) for n in exact], ""
    loose = [n for n in numbers if wanted in _alternatives(part.pin_name(n))]
    names = {part.pin_name(n) for n in loose}
    if len(names) == 1:
        return [(ref, n) for n in loose], ""
    if loose:
        found = ", ".join(part.label(n) for n in loose)
        return [], f"{text!r}: {pin!r} fits several pins of {ref}: {found}. Use the pin number"
    words = {w: n for n in numbers for w in (n, *_alternatives(part.pin_name(n))) if w}
    near = [words[w] for w in difflib.get_close_matches(wanted, words, 4, 0.5)]
    if near:
        options = ", ".join(part.label(n) for n in dict.fromkeys(near))
        return [], f"{text!r}: {ref} ({part.value}) has no pin {pin!r}. Nearest: {options}"
    return [], f"{text!r}: {ref} ({part.value}) has no pin {pin!r}. Pins: {_pins(part)}"


def _pins(part: PlanPart, limit: int = 40) -> str:
    numbers = part.numbers
    more = f" and {len(numbers) - limit} more" if len(numbers) > limit else ""
    return ", ".join(part.label(n) for n in numbers[:limit]) + more


def apply_netlist(plan: Plan, reply: NetlistReply) -> tuple[Plan, list[str]]:
    """The plan with this netlist, and every mistake in it."""
    errors: list[str] = []
    values = {}
    blocks, held = {b.ref: b for b in plan.blocks}, inside(plan.blocks)
    for item in reply.values:
        if item.ref in held or item.ref in blocks:
            errors.append(f"values: {item.ref} belongs to a block, so its value is fixed")
            continue
        if plan.part(item.ref) is None:
            errors.append(f"values: there is no part {item.ref!r}")
        values[item.ref] = item.value
    parts = [p.model_copy(update={"value": values.get(p.ref, p.value)}) for p in plan.parts]
    index = {p.ref: p for p in parts}
    owner: dict[tuple[str, str], str] = {}
    nets: dict[str, list[tuple[str, str]]] = defaultdict(list)

    def resolve(text: str) -> tuple[list[tuple[str, str]], str]:
        ref, _, name = text.strip().partition(".")
        if ref in blocks:
            return port_pins(blocks[ref], name)
        if ref in held:
            return [], f"{text!r}: {ref} is inside {held[ref]}, so join a port of {held[ref]} instead"
        return resolve_pin(index, text)

    for net in reply.nets:
        if not NET.fullmatch(net.name):
            errors.append(f"net {net.name!r}: use 1 to 40 letters, digits or _ + - . / ~")
            continue
        for text in net.pins:
            pins, problem = resolve(text)
            if problem:
                errors.append(f"net {net.name}: {problem}")
            for pin in pins:
                if owner.setdefault(pin, net.name) != net.name:
                    errors.append(f"{pin[0]}.{pin[1]} is on both {owner[pin]} and {net.name}")
                elif pin not in nets[net.name]:
                    nets[net.name].append(pin)
    unused = []
    for text in reply.no_connect:
        pins, problem = resolve(text)
        if problem:
            errors.append(f"no_connect: {problem}")
        for pin in pins:
            if pin in owner:
                errors.append(f"{pin[0]}.{pin[1]} is on net {owner[pin]} and also in no_connect")
            elif pin not in unused:
                unused.append(pin)
    errors += close(plan.blocks, owner, nets, unused)
    for part in parts:
        for group in part.joined:
            if len({owner.get((part.ref, n)) for n in group}) > 1:
                errors.append(
                    f"{part.ref}: pads {', '.join(group)} are one piece of copper, so they need "
                    "the same net"
                )
    if not errors:
        for name, pins in nets.items():
            if len(pins) < 2:
                where = ", ".join(f"{r}.{index[r].label(n)}" for r, n in pins) or "nothing"
                errors.append(f"net {name} joins only {where}; a net needs two pins or more")
        for part in parts:
            missing = [
                n for n in part.numbers if (part.ref, n) not in owner and (part.ref, n) not in unused
            ]
            if missing:
                listed = ", ".join(part.label(n) for n in missing)
                errors.append(
                    f"{part.ref} ({part.value}): pins {listed} are in no net and not in no_connect"
                )
    currents = {c.net: c.amps for c in reply.currents}
    volts = {c.net: c.volts for c in reply.currents if c.volts}
    errors += [f"currents: there is no net {n!r}" for n in currents if n not in nets]
    done = plan.model_copy(
        update={"parts": parts, "nets": dict(nets), "no_connect": unused, "currents": currents,
                "volts": volts}
    )  # fmt: skip
    return done, errors


def load_contacts(plan: Plan) -> dict[str, set[str]]:
    """The nets that each relay, triac or mains switch of the plan switches."""
    return contact_nets(Circuit(netlist_design(plan), {}))


def netlist_design(plan: Plan) -> Design:
    """The declared circuit as a design without a board, for the circuit checks."""
    owner = plan.net_of()
    return Design(
        name=plan.title,
        format="kicad",
        source="author",
        parts=[design_part(p, owner) for p in plan.parts],
        nets=[
            Net(name=name, nodes=[Node(ref=r, pin=n) for r, n in pins], volts=plan.volts.get(name))
            for name, pins in plan.nets.items()
        ],
    )


def design_part(part: PlanPart, owner: dict[tuple[str, str], str]) -> Part:
    return Part(
        ref=part.ref,
        value=part.value,
        lib_id=part.symbol or None,
        mpn=part.shape.mpn,
        datasheet=part.datasheet or None,
        joined=part.joined,
        footprint=part.shape.name,
        pins=[
            Pin(
                number=n,
                name=part.pin_name(n),
                etype=part.pin_types.get(n, "unspecified"),
                net=owner.get((part.ref, n)),
            )
            for n in part.numbers
        ],
    )


def describe(plan: Plan, nets: bool = True) -> dict:
    """The circuit as plain data for a prompt."""
    owner = plan.net_of()
    listed = [
        {
            "ref": p.ref,
            "value": p.value[:80],
            "footprint": p.shape.name[:80],
            "pins": {
                n: " ".join(
                    filter(None, (p.pin_name(n)[:60] or ("function not known" if n in p.unnamed else ""),
                                  p.pin_types.get(n, "")))
                )
                for n in p.numbers
            },
        }
        for p in (plan.parts if nets else without(plan.parts, plan.blocks))
    ]
    if not nets:
        return {"parts": listed, **({"blocks": described(plan.blocks)} if plan.blocks else {})}
    return {
        "parts": listed,
        "nets": {
            name: [f"{r}.{plan.part(r).label(n)}" for r, n in pins]
            for name, pins in plan.nets.items()
        },
        "not_connected": [
            f"{p.ref}.{p.label(n)}" for p in plan.parts for n in p.numbers
            if (p.ref, n) not in owner
        ],
    }  # fmt: skip


def box(part: PlanPart) -> tuple[float, float, float, float]:
    """Courtyard extent in the part frame, never smaller than its pads."""
    points = list(part.shape.courtyard)
    for pad in part.shape.pads:
        a = math.radians(pad.rotation)
        loops = pad.polygons or [
            [(sx * pad.width / 2, sy * pad.height / 2) for sx in (-1, 1) for sy in (-1, 1)]
        ]
        for loop in loops:
            for x, y in loop:
                points.append((
                    pad.x + x * math.cos(a) + y * math.sin(a),
                    pad.y + y * math.cos(a) - x * math.sin(a),
                ))  # fmt: skip
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def part_area(plan: Plan) -> float:
    return sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in map(box, plan.parts))


def leaded(part: PlanPart) -> bool:
    """Whether every pad has a hole, so that the part can stand on either side."""
    pads = [p for p in part.shape.pads if _copper(p)]
    return bool(pads) and all(p.drill for p in pads)


def size_problem(plan: Plan, machine: Machine) -> str:
    """Why this board size cannot work, or an empty string."""
    if not (plan.size_fixed or plan.size_limit):
        return ""
    w, h = plan.width, plan.height
    if machine.max_size:
        small, large = sorted(machine.max_size)
        if min(w, h) > small or max(w, h) > large:
            return f"{w:g} x {h:g} mm is larger than {machine.name} makes ({large:g} x {small:g} mm)"
    need, sides = part_area(plan), 2 if machine.max_layers > 1 else 1
    room = plan.space()
    if sides == 1 and not machine.plated_holes:
        # Through-hole parts stand on the far side, so the fuller side decides.
        behind = part_area(plan.model_copy(update={"parts": [p for p in plan.parts if leaded(p)]}))
        need = max(behind, need - behind)
    if need > room * sides:
        shape = "" if plan.outline.shape in ("fit", "rect") else f"{plan.outline.shape} of "
        return (
            f"the parts need {need:.0f} mm2 with their courtyards, but the {shape}{w:g} x {h:g} mm "
            f"offers {room * sides:.0f} mm2 on {sides} side{'s' * (sides > 1)}"
        )
    for part in plan.parts:
        x0, y0, x1, y1 = box(part)
        a, b = x1 - x0, y1 - y0
        if min(a, b) > min(w, h) or max(a, b) > max(w, h):
            return f"{part.ref} ({part.value}) needs {a:.1f} x {b:.1f} mm, more than the board has"
    return ""


PLACED = ("edge", "corner", "fixed")


def check_demands(count: int, demands: list[Demand]) -> list[str]:
    """Placement demands that the reply forgot or left without a rule or a reason."""
    errors = []
    numbers = Counter(d.number for d in demands)
    for n in range(1, count + 1):
        if numbers[n] != 1:
            errors.append(f"demands: placement demand {n} needs exactly one entry")
    for d in demands:
        if not 1 <= d.number <= count:
            errors.append(f"demands: there is no placement demand {d.number}")
        if not d.rules and not d.unmet:
            errors.append(f"demands: demand {d.number} has no rules and no reason in unmet")
    return errors


def with_demands(idea: Idea, demands: list[Demand], stated: int = 1000) -> Idea:
    """The idea with every demanded rule, which replaces the idea's own spot for those parts.

    Only the first `stated` demands come from the description. How near the others put two parts
    is our own guess, so the search may loosen it.
    """
    asked = [
        r.model_copy(update={"must": d.number <= stated or r.kind != "near"})
        for d in demands for r in d.rules
    ]  # fmt: skip
    held = {i for r in asked if r.kind in PLACED for i in r.items}
    own = []
    for rule in idea.rules:
        items = [i for i in rule.items if i not in held] if rule.kind in PLACED else rule.items
        if items:
            own.append(rule.model_copy(update={"items": items}))
    return idea.model_copy(update={"rules": _one_near_each([*asked, *own])})


def _one_near_each(rules: list[Rule]) -> list[Rule]:
    """A small part cannot sit by two far pins of one chip, so the first such wish wins."""
    kept, seen = [], set()
    for rule in rules:
        if rule.kind == "near":
            pair = frozenset(i.partition(".")[0] for i in rule.items)
            if pair in seen and not rule.must:
                continue
            seen.add(pair)
        kept.append(rule)
    return kept


def check_mouths(sideways: list[str], reply: LayoutReply) -> list[str]:
    """Connectors that open sideways and would end up away from an edge."""

    def held(rules) -> set[str]:
        return {i for r in rules if r.kind in PLACED for i in r.items}

    always = held(r for d in reply.demands for r in d.rules)
    return [
        f"idea {idea.name!r}: {ref} opens sideways, so give it an edge or corner rule"
        for idea in reply.ideas for ref in sideways if ref not in always | held(idea.rules)
    ]  # fmt: skip


def check_ideas(plan: Plan, ideas: list[Idea], machine: Machine) -> list[str]:
    """Mistakes in the layout ideas, by idea and rule."""
    index = {p.ref: p for p in plan.parts}
    errors, seen = [], {}
    for idea in ideas:
        fixed, bottoms = set(), set()
        for n, rule in enumerate(idea.rules, 1):
            where = f"idea {idea.name!r} rule {n} ({rule.kind})"
            for item in rule.items:
                if rule.kind == "near" and "." in item:
                    problem = resolve_pin(index, item)[1]
                    if problem:
                        errors.append(f"{where}: {problem}")
                elif item not in index:
                    near = difflib.get_close_matches(item, index, 3, 0.4) or sorted(index)[:8]
                    errors.append(f"{where}: no part {item!r}. Parts: {', '.join(near)}")
            refs = [i.partition(".")[0] for i in rule.items]
            if len(set(refs)) != len(refs):
                errors.append(f"{where}: names a part twice")
            if rule.kind in ("near", "apart") and len(refs) != 2:
                errors.append(f"{where}: needs exactly two items")
            room = math.hypot(plan.width, plan.height)
            if rule.kind == "apart" and room and rule.distance >= room:
                errors.append(f"{where}: {rule.distance:g} mm does not fit on a board of "
                              f"{plan.width:g} x {plan.height:g} mm")  # fmt: skip
            if rule.kind in ("row", "column", "group") and len(refs) < 2:
                errors.append(f"{where}: needs two parts or more")
            if rule.kind == "corner" and (len(refs) != 1 or "-" not in rule.edge):
                errors.append(f"{where}: needs one part and a corner such as top-left")
            if rule.kind == "edge" and (not rule.edge or "-" in rule.edge):
                errors.append(f"{where}: name the edge: left, right, top or bottom")
            if rule.kind == "fixed":
                if len(refs) != 1:
                    errors.append(f"{where}: fixes one part")
                if fixed & set(refs):
                    errors.append(f"{where}: {refs[0]} is fixed twice")
                fixed |= set(refs)
            if rule.kind == "bottom":
                bottoms |= set(refs)
        if bottoms and machine.max_layers < 2:
            errors.append(f"idea {idea.name!r}: {machine.name} makes one copper layer, so no part "
                          "can go on the bottom")  # fmt: skip
        key = tuple(
            sorted((r.kind, tuple(r.items), r.edge, round(r.distance)) for r in idea.rules)
        )
        if key in seen:
            errors.append(f"idea {idea.name!r} has the same rules as {seen[key]!r}")
        seen[key] = idea.name
    return errors
