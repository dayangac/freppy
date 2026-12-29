from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import TYPE_CHECKING

from pydantic import BaseModel

from ...models import Design
from ..source import Source
from .entries import Entries, Saved
from .judge import first_problem, judge
from .known import design_and_facts, key_of
from .model import Entry, Sheet, Verdict
from .sheet import make_sheet

if TYPE_CHECKING:
    from ...engine import Engine


class State(BaseModel):
    """The entries with what freppy makes of them. `changed`: they belong to an older board."""

    entries: dict[str, Entry] = {}
    verdicts: dict[str, Verdict] = {}
    first: str | None = None
    changed: bool = False
    lost: int = 0


class View(BaseModel):
    sheet: Sheet
    state: State


def state_of(sheet: Sheet, saved: Saved) -> State:
    steps = {s.id: s for s in sheet.steps}
    entries = {k: e for k, e in saved.entries.items() if k in steps}
    values = {k: e.value for k, e in entries.items() if e.value is not None and steps[k].expect}
    return State(
        entries=entries,
        verdicts={k: judge(steps[k], v) for k, v in values.items()},
        first=first_problem(sheet, values),
        changed=bool(saved.entries) and saved.digest != sheet.digest,
        lost=len(saved.entries) - len(entries),
    )


class Service:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        # A tick must not work out the whole sheet again.
        self._kept: OrderedDict[str, Sheet] = OrderedDict()

    async def sheet(self, source: Source) -> tuple[Sheet, Design]:
        design, facts = await design_and_facts(self.engine, source)
        sheet = await asyncio.to_thread(make_sheet, design, facts)
        self._keep(source, sheet)
        return sheet, design

    def _keep(self, source: Source, sheet: Sheet) -> None:
        self._kept[source.model_dump_json()] = sheet
        while len(self._kept) > 8:
            self._kept.popitem(last=False)

    def entries(self, source: Source) -> Entries:
        return Entries(self.engine.root, key_of(self.engine, source))

    async def view(self, source: Source) -> View:
        sheet, _ = await self.sheet(source)
        saved = await asyncio.to_thread(self.entries(source).read)
        return View(sheet=sheet, state=state_of(sheet, saved))

    async def enter(self, source: Source, step: str, entry: Entry, digest: str) -> State:
        sheet = self._kept.get(source.model_dump_json())
        if sheet is None or sheet.digest != digest:
            sheet, _ = await self.sheet(source)
        found = next((s for s in sheet.steps if s.id == step), None)
        if found is None:
            raise ValueError(
                "the board has changed and no longer has this step; load the page again"
            )
        if entry.value is not None:
            judge(found, entry.value)
        saved = await asyncio.to_thread(self.entries(source).set, step, entry, sheet.digest)
        return state_of(sheet, saved)

    async def clear(self, source: Source) -> None:
        await asyncio.to_thread(self.entries(source).clear)
