from __future__ import annotations

import math
import re

from ...author.blocks import BlockPort, Pin, PlacedBlock
from ...models import Cite, Limit, Model, PartFacts, PinFact
from .formulas import FORMULAS, nearest
from .library import BlockError
from .model import Block, Number

_PREFIXES = ((1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"))


class PlacedPart(Model):
    ref: str
    value: str
    role: str
    symbol: str
    footprint: str
    faces: str = ""
    edge_at: float = 0


class Expanded(PlacedBlock):
    parts: list[PlacedPart]


def shown(value: float, unit: str = "") -> str:
    """`5100` as `5.1k`, with a plain u for micro as KiCad users write it."""
    if not value:
        return f"0{unit}"
    size, sign = next(p for p in _PREFIXES if abs(value) >= p[0] * 0.99999 or p[1] == "p")
    return f"{float(f'{value / size:.4g}'):g}{sign}{unit}"


def settle(block: Block, params: dict[str, float]) -> dict[str, float]:
    """Every parameter and calculated value. Raises BlockError with all reasons."""
    wrong = [
        f"{block.id} has no parameter {n!r}; it has {', '.join(block.params) or 'none'}"
        for n in params if n not in block.params
    ]  # fmt: skip
    values = {n: float(params.get(n, p.default)) for n, p in block.params.items()}
    for name, p in block.params.items():
        if not p.low <= values[name] <= p.high:
            wrong.append(
                f"{block.id}: {name} is {values[name]:g} {p.unit}, but it must be "
                f"{p.low:g} to {p.high:g} {p.unit} ({p.about})"
            )
    if wrong:
        raise BlockError("; ".join(wrong))
    left = dict(block.calcs)
    while left:
        ready = [
            n for n, c in left.items()
            if not any(isinstance(a, str) and a[1:] in left for a in c.args.values())
        ]  # fmt: skip
        if not ready:
            raise BlockError(f"{block.id}: {', '.join(left)} depend on each other")
        for name in ready:
            calc = left.pop(name)
            args = {k: number(a, values) for k, a in calc.args.items()}
            try:
                got = float(FORMULAS[calc.formula].run(**args))
                values[name] = nearest(got, calc.series) if calc.series else got
            except (ValueError, ZeroDivisionError, OverflowError) as e:
                raise BlockError(f"{block.id}: {name} cannot be worked out: {e}") from None
    for limit in block.limits:
        got = number(limit.value, values)
        low, high = number(limit.low, values), number(limit.high, values)
        if (low is not None and got < low - 1e-9) or (high is not None and got > high + 1e-9):
            ends = " and ".join(
                f"at {word} {x:.4g}" for word, x in (("least", low), ("most", high)) if x is not None
            )
            wrong.append(f"{block.id}: {limit.says} ({got:.4g}, allowed {ends})")
    if wrong:
        raise BlockError("; ".join(wrong))
    return values


def number(value: Number | None, values: dict[str, float]) -> float | None:
    if isinstance(value, str):
        return values[value[1:]]
    return value


def expand(block: Block, ref: str, params: dict[str, float], taken: set[str]) -> Expanded:
    """The block with part names that are free on this board. Raises BlockError."""
    values = settle(block, params)
    names: dict[str, str] = {}
    used = set(taken)
    for own in block.parts:
        kind, n = own.rstrip("0123456789"), 1
        while f"{kind}{n}" in used:
            n += 1
        names[own] = f"{kind}{n}"
        used.add(names[own])

    def pin(text: str) -> Pin:
        part, _, number_ = text.partition(".")
        return names[part], number_

    def item(text: str) -> str:
        part, dot, rest = text.partition(".")
        return f"{names[part]}{dot}{rest}"

    def value_of(part) -> str:
        if part.value.startswith("$"):
            return shown(values[part.value[1:]], part.unit if part.unit == "F" else "")
        return part.value

    return Expanded(
        ref=ref,
        refs=names,
        block=block.id,
        title=block.title,
        params={n: values[n] for n in block.params},
        parts=[
            PlacedPart(
                ref=names[own], value=value_of(p), role=p.role, symbol=p.symbol,
                footprint=p.footprint, faces=p.faces, edge_at=p.edge_at,
            )
            for own, p in block.parts.items()
        ],
        ports={
            name: BlockPort(
                kind=p.kind, about=p.about, pins=[pin(x) for x in block.nets[name]],
                low=number(p.low, values), high=number(p.high, values),
                amps=number(p.amps, values), peak=number(p.peak, values), optional=p.optional, otherwise=p.otherwise,
            )
            for name, p in block.ports.items()
        },
        nets={
            f"{ref}_{name}": [pin(x) for x in pins]
            for name, pins in block.nets.items() if name not in block.ports
        },
        amps={
            name if name in block.ports else f"{ref}_{name}": number(a, values)
            for name, a in block.amps.items()
        },
        unused=[pin(x) for x in block.unused],
        rules=[r.model_copy(update={"items": [item(i) for i in r.items]}) for r in block.rules],
        facts=facts_of(block, names),
        needs=block.needs,
    )  # fmt: skip


def facts_of(block: Block, names: dict[str, str]) -> dict[str, PartFacts]:
    """What the documents say about the chips, in the form the circuit checks read."""
    found: dict[str, PartFacts] = {}
    for fact in block.facts:
        source = block.sources[fact.source]
        cite = Cite(source=source.url, page=fact.page, quote=fact.quote)
        own = fact.limit.part if fact.limit else fact.need and fact.need.partition(".")[0]
        if not own:
            continue
        facts = found.setdefault(
            names[own], PartFacts(mpn=block.parts[own].mpn, source=source.url)
        )
        if limit := fact.limit:
            facts.limits.append(
                Limit(
                    parameter=limit.parameter, pin=limit.pin and limit.pin.partition(".")[2],
                    min=limit.low, typ=limit.typical, max=limit.high, unit=limit.unit,
                    kind=limit.kind, cite=cite,
                )
            )  # fmt: skip
        if fact.need:
            number_ = fact.need.partition(".")[2]
            facts.requirements.append(
                PinFact(number=number_, name=number_, requirement=fact.says, cite=cite)
            )
    return found


_VALUE = re.compile(r"(\d+(?:\.\d+)?)\s*([pnumkM]?)")
_SIZES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6}


def plain(value: str) -> float | None:
    """The number in a value such as `4.7uF` or `5.1k`."""
    match = _VALUE.match(value)
    if not match:
        return None
    got = float(match[1]) * _SIZES[match[2]]
    return got if math.isfinite(got) else None
