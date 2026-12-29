from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ...checks.kinds import kind_of
from ...export.source import board_path
from ...models import Design, PartFacts
from ...parts import use_project
from ..bringup.known import design_and_facts, stored_facts
from ..edit.router import desk_of
from ..source import Source
from .compare import Swap
from .make import make, same_pads
from .model import Ask, Made, Result, Row
from .words import ANSWER

if TYPE_CHECKING:
    from ...engine import Engine


class Service:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def parts(self, source: Source) -> tuple[bool, list[Row]]:
        design, _ = await design_and_facts(self.engine, source)
        rows = [
            Row(ref=p.ref, value=p.value, footprint=p.footprint or "", pins=len(p.pins), kind=kind_of(p))
            for p in design.parts if p.pins and not p.dnp
        ]  # fmt: skip
        return design.board is not None, rows

    async def swap(
        self, design: Design, facts: dict[str, PartFacts], ask: Ask
    ) -> tuple[Swap, Result]:
        use_project(self.engine.root)
        first = await asyncio.to_thread(Swap, design, facts, ask)
        # What an earlier check read about the new part counts too; nothing is downloaded.
        known = await stored_facts(self.engine, first.after)
        if known.get(ask.ref):
            first = await asyncio.to_thread(Swap, design, facts, ask, known[ask.ref])
        return first, first.result(await asyncio.to_thread(same_pads, first))

    async def compare(self, source: Source, ask: Ask) -> Result:
        design, facts = await design_and_facts(self.engine, source)
        return (await self.swap(design, facts, ask))[1]

    async def make(self, source: Source, ask: Ask, anyway: bool = False) -> Made:
        """A new version with the new part. What does not fit is never made."""
        design, files = await desk_of(self.engine)._read(source)
        _, facts = await design_and_facts(self.engine, source)
        swap, result = await self.swap(design, facts, ask)
        if design.board is None:
            raise ValueError("this design has no board yet, only a schematic")
        if source.build_id is None and board_path(design) is None:
            raise ValueError("only a KiCad board can be saved as a copy")
        if result.state == "no":
            raise ValueError(f"{ANSWER['no']}: {result.headline}")
        if not result.can_make:
            raise ValueError(
                f"No version can be made, because not every pin has its place. {result.headline}"
            )
        if result.state == "unknown" and not anyway:
            raise ValueError(f"{ANSWER['unknown']}: {result.headline} Say that you want it anyway")
        return await make(self.engine, source, swap, result, design, files)
