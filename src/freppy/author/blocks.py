from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import Field

from ..models import Machine, Model, PartFacts
from .schemas import BlockUse, Idea, Rule

if TYPE_CHECKING:
    from .plan import Plan, PlanPart
    from .toolkit import Toolkit

Pin = tuple[str, str]


class BlockPort(Model):
    """A net of a block that the rest of the board joins. Its volts are what it gives or takes."""

    kind: Literal["supplies", "takes", "ground", "signal"]
    about: str
    pins: list[Pin]
    low: float | None = None
    high: float | None = None
    amps: float | None = Field(None, description="most it gives or draws over time")
    peak: float | None = Field(None, description="the same for a moment")
    optional: bool = False
    otherwise: str = Field("", description="port or inner net that an open port is joined to")

    def shown(self) -> str:
        words = [self.about]
        if self.low is not None and self.high is not None:
            words.append(f"{self.kind if self.kind != 'signal' else 'takes'} {self.low:g} to {self.high:g} V")
        if self.kind == "supplies" and self.amps:
            words.append(f"set for {self.amps:g} A")
        if self.optional:
            words.append("may stay open")
        return "; ".join(words)


class PlacedBlock(Model):
    """A block on a board: real part names, numbers worked out, nothing left to choose."""

    ref: str
    block: str
    title: str
    params: dict[str, float] = Field(default_factory=dict)
    refs: dict[str, str] = Field(description="part names in the block and on the board")
    ports: dict[str, BlockPort]
    nets: dict[str, list[Pin]] = Field(description="inner nets, by their name on the board")
    amps: dict[str, float] = Field({}, description="current of inner nets")
    unused: list[Pin] = Field(default_factory=list)
    rules: list[Rule] = Field(default_factory=list)
    facts: dict[str, PartFacts] = Field(default_factory=dict)
    needs: list[str] = Field(default_factory=list)


class Blocks(Protocol):
    """What a build needs from a library of blocks. Raises ValueError with words for the model."""

    def prompt(self, machine: Machine) -> str: ...

    def check(self, uses: list[BlockUse]) -> list[str]: ...

    def insert(
        self, plan: Plan, uses: list[BlockUse], toolkit: Toolkit, machine: Machine
    ) -> Plan: ...

    def settle(self, plan: Plan) -> tuple[Plan, list[str]]: ...


def inside(blocks: Iterable[PlacedBlock]) -> dict[str, str]:
    """The block that owns each of its parts."""
    return {ref: b.ref for b in blocks for ref in b.refs.values()}


def port_pins(block: PlacedBlock, name: str) -> tuple[list[Pin], str]:
    port = block.ports.get(name) or next(
        (p for n, p in block.ports.items() if n.lower() == name.lower()), None
    )
    if port:
        return port.pins, ""
    return [], f"'{block.ref}.{name}': {block.ref} has no port {name!r}. Ports: {', '.join(block.ports)}"


def close(
    blocks: list[PlacedBlock], owner: dict[Pin, str], nets: dict[str, list[Pin]], unused: list[Pin]
) -> list[str]:
    """Add what a block joins inside itself, and settle its open ports. Returns the mistakes."""
    errors = []
    for block in blocks:
        joined = {n: owner.get(p.pins[0]) for n, p in block.ports.items()}
        for name, pins in block.nets.items():
            if name in nets:
                errors.append(f"net {name} is an inner net of {block.ref}; choose another name")
            nets[name] = list(pins)
            joined[name.removeprefix(f"{block.ref}_")] = name
        for name, port in block.ports.items():
            net = joined[name]
            if net:
                if {r for r, _ in nets[net]} <= set(block.refs.values()):
                    errors.append(f"net {net} joins {block.ref}.{name} to nothing outside {block.ref}")
                continue
            for pin in port.pins:
                if pin in unused:
                    unused.remove(pin)
            if not port.optional:
                errors.append(f"{block.ref}.{name} must be joined ({port.about})")
            elif port.otherwise and joined.get(port.otherwise):
                nets[joined[port.otherwise]] += port.pins
            else:
                unused += port.pins
        unused += block.unused
        owner.update({pin: net for net, pins in nets.items() for pin in pins})
    return errors


def described(blocks: list[PlacedBlock]) -> list[dict[str, Any]]:
    return [
        {"ref": b.ref, "title": b.title, "ports": {n: p.shown() for n, p in b.ports.items()},
         "needs": b.needs}
        for b in blocks
    ]  # fmt: skip


def with_rules(idea: Idea, blocks: list[PlacedBlock]) -> Idea:
    """The idea with the placement that each block needs. Where a part sits on the edge stays free."""
    if not blocks:
        return idea
    held = inside(blocks)

    def own(rule: Rule) -> bool:
        owners = {held.get(i.partition(".")[0]) for i in rule.items}
        return rule.kind == "near" and not rule.must and len(owners) == 1 and None not in owners

    kept = [r for r in idea.rules if not own(r)]
    placed = {i for r in kept if r.kind in ("edge", "corner", "fixed") for i in r.items}
    added = [
        r.model_copy(update={"must": True}) for b in blocks for r in b.rules
        if r.kind not in ("edge", "corner", "fixed") or not placed & set(r.items)
    ]  # fmt: skip
    return idea.model_copy(update={"rules": [*added, *kept]})


def only_in_one(
    blocks: list[PlacedBlock], places: Iterable[tuple[str | None, str | None, str | None]]
) -> bool:
    """Whether all places (part, pin, net) lie inside one block, where the netlist changes nothing."""
    places = list(places)

    def holds(block: PlacedBlock) -> bool:
        parts = set(block.refs.values())
        inner = {*block.unused, *(pin for pins in block.nets.values() for pin in pins)}
        return all(
            (ref in parts and (not pin or (ref, pin) in inner)) if ref else net in block.nets
            for ref, pin, net in places
        )

    return bool(places) and any(holds(b) for b in blocks)


def without(parts: list[PlanPart], blocks: list[PlacedBlock]) -> list[PlanPart]:
    held = inside(blocks)
    return [p for p in parts if p.ref not in held]
