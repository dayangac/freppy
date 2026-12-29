from __future__ import annotations

import re
from collections import Counter
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ...author.schemas import Rule
from ...models import Model
from .formulas import FORMULAS

# A number, or `$name` for a parameter or a calculated value.
Number = float | Annotated[str, Field(pattern=r"^\$[a-z][a-z0-9_]{0,30}$")]
Ref = Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9]\d?$")]
PinName = Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9]\d?\.[A-Za-z0-9]{1,6}$")]
Short = Annotated[str, Field(min_length=1, max_length=160)]
Text = Annotated[str, Field(min_length=1, max_length=500)]
NAME = re.compile(r"[A-Z][A-Z0-9_]{0,15}")


class Port(Model):
    """A net of the block that the rest of the board connects to.

    A supplying port gives `low` to `high` volts, any other port accepts them. `otherwise` says
    what an open port gets: a net of the block, or nothing.
    """

    kind: Literal["supplies", "takes", "ground", "signal"]
    about: Short
    low: Number | None = None
    high: Number | None = None
    amps: Number | None = Field(None, description="most it gives, or most it draws, over time")
    peak: Number | None = Field(None, description="the same for a moment")
    optional: bool = False
    otherwise: str = ""


class Param(Model):
    about: Short
    unit: Literal["V", "A", "ohm", "F", "Hz"]
    default: float
    low: float
    high: float


class Calc(Model):
    formula: str
    args: dict[str, Number]
    series: Literal["", "E24", "E96"] = ""

    @model_validator(mode="after")
    def _known(self) -> Calc:
        if self.formula not in FORMULAS:
            raise ValueError(f"no formula {self.formula!r}; there are {', '.join(FORMULAS)}")
        need = set(FORMULAS[self.formula].args)
        if need != set(self.args):
            raise ValueError(f"{self.formula} needs exactly {', '.join(sorted(need))}")
        return self


class Limit(Model):
    """A value that must stay in a range, or the block is refused."""

    value: Number
    low: Number | None = None
    high: Number | None = None
    says: Short


class Rating(Model):
    """What a part can take (`most`) beside what this circuit puts on it (`sees`)."""

    kind: Literal["volts", "amps", "saturation", "watts"]
    most: float
    sees: Number


class BlockPart(Model):
    role: Short
    value: str = Field(min_length=1, max_length=60, description="or `$name` with `unit`")
    unit: Literal["", "ohm", "F"] = ""
    symbol: str
    footprint: str
    mpn: str = Field(max_length=60)
    maker: str = Field(max_length=60)
    tolerance: str = ""
    dielectric: str = ""
    ratings: list[Rating] = Field(default_factory=list)
    swaps: list[Short] = Field(default_factory=list)
    # A side of the footprint that must look over the board edge, and where that edge lies.
    faces: Literal["", "left", "right", "top", "bottom"] = ""
    edge_at: float = 0


class Source(Model):
    title: Short
    maker: Short
    url: str = Field(pattern=r"^https?://[^\s]+$")


class PinLimit(Model):
    pin: PinName | None = None
    part: Ref
    parameter: Short
    low: float | None = None
    typical: float | None = None
    high: float | None = None
    unit: str
    kind: Literal["absolute", "recommended", "typical"] = "recommended"


class Fact(Model):
    """One thing a document says, and what in the block rests on it."""

    says: Text
    source: str
    page: int = Field(ge=1)
    quote: str = Field(min_length=3, max_length=400)
    about: list[str] = Field(min_length=1, description="parts, ports, pins, parameters, limits")
    limit: PinLimit | None = None
    need: PinName | None = Field(None, description="set if the fact is a demand on this pin")


class Choice(Model):
    """A value no document gives, with our reason for it."""

    about: list[str] = Field(min_length=1)
    why: Text


class Case(Model):
    """One use that the checks build: parameters, and the optional ports that are connected."""

    name: Short
    params: dict[str, float] = Field(default_factory=dict)
    ports: list[str] = Field(default_factory=list)


class Block(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{2,40}$")
    title: Short
    about: Text = Field(description="when to take it, for whoever picks")
    group: Literal["power", "controller", "interface", "driver"]
    ports: dict[str, Port]
    params: dict[str, Param] = Field(default_factory=dict)
    calcs: dict[str, Calc] = Field(default_factory=dict)
    limits: list[Limit] = Field(default_factory=list)
    parts: dict[Ref, BlockPart]
    nets: dict[str, list[PinName]]
    amps: dict[str, Number] = Field({}, description="highest continuous current per net")
    unused: list[PinName] = Field(default_factory=list)
    rules: list[Rule] = Field(default_factory=list)
    needs: list[Text] = Field([], description="what must be true around the block")
    sources: dict[str, Source]
    facts: list[Fact] = Field(min_length=1)
    choices: list[Choice] = Field(default_factory=list)
    cases: list[Case] = Field(min_length=1)
    notice: str = ""

    @model_validator(mode="after")
    def _whole(self) -> Block:
        wrong = list(self._mistakes())
        if wrong:
            raise ValueError("; ".join(wrong[:8]))
        return self

    def _mistakes(self):
        for name in (*self.nets, *self.ports):
            if not NAME.fullmatch(name):
                yield f"net {name!r}: capitals, digits and _ only"
        for name, port in self.ports.items():
            if name not in self.nets:
                yield f"port {name} has no net"
            if port.otherwise and (port.otherwise not in self.nets or not port.optional):
                yield f"port {name}: `otherwise` needs an optional port and a net of the block"
        used = Counter(p for pins in self.nets.values() for p in pins)
        used.update(self.unused)
        yield from (f"pin {p} is used {n} times" for p, n in used.items() if n > 1)
        refs = {p.partition(".")[0] for p in used}
        yield from (f"part {r} is on no net" for r in self.parts if r not in refs)
        yield from (f"there is no part {r}" for r in sorted(refs - set(self.parts)))
        yield from (f"amps: no net {n}" for n in self.amps if n not in self.nets)
        known = {*self.params, *self.calcs}
        for name in self._names():
            if name not in known:
                yield f"${name} is neither a parameter nor calculated"
        for name, p in self.params.items():
            if not p.low <= p.default <= p.high:
                yield f"parameter {name}: the default is out of range"
        for rule in self.rules:
            for item in rule.items:
                if item.partition(".")[0] not in self.parts:
                    yield f"rule {rule.kind}: no part {item}"
        yield from (f"fact cites no source {f.source!r}" for f in self.facts if f.source not in self.sources)
        for case in self.cases:
            yield from (f"case {case.name!r}: no parameter {p}" for p in case.params if p not in self.params)
            yield from (f"case {case.name!r}: no port {p}" for p in case.ports if p not in self.ports)

    def _names(self):
        numbers = [*self.amps.values()]
        for port in self.ports.values():
            numbers += [port.low, port.high, port.amps, port.peak]
        for calc in self.calcs.values():
            numbers += calc.args.values()
        for limit in self.limits:
            numbers += [limit.value, limit.low, limit.high]
        for part in self.parts.values():
            numbers += [part.value, *(r.sees for r in part.ratings)]
        return {n[1:] for n in numbers if isinstance(n, str) and n.startswith("$")}


class Use(Model):
    """A block put on a board: `B1`, which block, and its parameters."""

    ref: str = Field(pattern=r"^B[1-9]\d?$")
    block: str = Field(max_length=60)
    params: dict[str, float] = Field(default_factory=dict)
