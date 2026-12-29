from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ..bringup.known import design_and_facts
from ..source import Source
from .compare import Bench, fit
from .model import Choice, Fit, Kind, Overview
from .things import ENTRIES, typed

if TYPE_CHECKING:
    from ...engine import Engine


def catalog() -> list[Choice]:
    return [
        Choice(
            id=e.id,
            title=e.title,
            group=e.group,
            sides=e.join == "stack" and e.rows == 2,
            variants=[
                Kind(
                    id=v.id,
                    title=v.title,
                    order=[p.name for p in v.pins],
                    source=v.source,
                    read_on=v.read_on,
                    compare=v.compare,
                    remark=v.remark,
                )
                for v in e.variants
            ],
        )
        for e in ENTRIES
    ]


def held(
    bench: Bench,
    ref: str,
    thing: str | None,
    pins: str | None,
    variant: str | None = None,
    side: str | None = None,
    gives: bool = False,
) -> Fit:
    if (thing is None) == (pins is None):
        raise ValueError("name one thing from the list, or type its pins")
    return fit(bench, ref, thing if thing is not None else typed(pins or "", gives), variant, side)


class Service:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def bench(self, source: Source) -> Bench:
        design, facts = await design_and_facts(self.engine, source)
        return await asyncio.to_thread(Bench, design, facts)

    async def overview(self, source: Source) -> Overview:
        bench = await self.bench(source)
        return Overview(
            has_board=bench.design.board is not None, plugs=bench.plugs(), things=catalog()
        )
