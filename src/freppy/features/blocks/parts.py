from __future__ import annotations

from ...author.circuit import touching_pads, unmakeable
from ...author.mouth import Mouth
from ...author.plan import PlanPart
from ...author.toolkit import Toolkit
from ...models import Machine
from .expand import Expanded
from .library import BlockError

# KiCad renamed the shield of its connectors after version 9.
_RENAMED = {"S1": "SH"}


def _follow_library(placed: Expanded, toolkit: Toolkit) -> None:
    """Call the pins of the block as the installed library does."""
    symbols = {p.ref: p.symbol for p in placed.parts}
    lists = [*placed.nets.values(), *(p.pins for p in placed.ports.values()), placed.unused]
    for pins in lists:
        for i, (ref, pin) in enumerate(pins):
            if pin not in _RENAMED:
                continue
            try:
                known = {p.number for p in toolkit.load_symbol(symbols[ref]).pins}
            except ValueError:
                continue
            if pin not in known and _RENAMED[pin] in known:
                pins[i] = (ref, _RENAMED[pin])


def real_parts(
    placed: Expanded, toolkit: Toolkit, machine: Machine | None = None
) -> list[PlanPart]:
    """The library parts of a block, with every pin it names. Raises BlockError."""
    _follow_library(placed, toolkit)
    named = [*placed.nets.values(), *(p.pins for p in placed.ports.values()), placed.unused]
    wanted: dict[str, set[str]] = {}
    for ref, pin in (x for pins in named for x in pins):
        wanted.setdefault(ref, set()).add(pin)
    found = []
    for part in placed.parts:
        where = f"{placed.block}, {part.ref} ({part.value})"
        try:
            symbol = toolkit.load_symbol(part.symbol)
            shape = toolkit.load_part(part.footprint)
        except ValueError as e:
            raise BlockError(f"{where}: {e}") from None
        pins = {p.number: p for p in symbol.pins}
        shape.pin_names = {n: p.name for n, p in pins.items() if p.name}
        shape.mpn = None
        mouth = toolkit.find_mouth(part.footprint) if part.ref[0] in "JP" else None
        if part.faces:
            shape.courtyard = inside(shape.courtyard, part.faces, part.edge_at)
            mouth = Mouth(side=part.faces, line=part.edge_at, how="stated by the block")
        one = PlanPart(
            ref=part.ref, value=part.value, role=part.role, source=part.footprint, shape=shape,
            symbol=part.symbol,
            pin_types={n: p.etype for n, p in pins.items()},
            datasheet="" if symbol.datasheet == "~" else symbol.datasheet, mouth=mouth,
        )  # fmt: skip
        pads = set(one.numbers)
        for what, missing in (
            (f"symbol {part.symbol} lacks pins", wanted[part.ref] - set(pins)),
            (f"footprint {part.footprint} lacks pads", set(pins) - pads),
            ("the block leaves out pins", pads - wanted[part.ref]),
        ):
            if missing:
                raise BlockError(f"{where}: {what} {', '.join(sorted(missing))}")
        one.joined = touching_pads(toolkit, one)
        if machine and (problem := unmakeable(toolkit, machine, one)):
            raise BlockError(f"{where}: {machine.name} cannot make its footprint: {problem}")
        found.append(one)
    return found


def inside(
    loop: list[tuple[float, float]], side: str, line: float
) -> list[tuple[float, float]]:
    """The part of a courtyard that lies on the board, when the board edge is at `line`."""
    axis, sign = (0 if side in ("left", "right") else 1), (1 if side in ("left", "top") else -1)

    def depth(p) -> float:
        return sign * (p[axis] - line)

    kept: list[tuple[float, float]] = []
    for a, b in zip(loop, [*loop[1:], *loop[:1]], strict=True):
        if depth(a) > 1e-9:
            kept.append(a)
        if (depth(a) > 1e-9) != (depth(b) > 1e-9):
            t = depth(a) / (depth(a) - depth(b))
            kept.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return kept
