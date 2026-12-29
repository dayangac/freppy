from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ...engine.fills import without_fills
from .model import FindingChanges, Pair
from .revisions import GitError, commits
from .sources import Side, _place_in, compare_sides, opened

if TYPE_CHECKING:
    from ...engine import Engine

# Each comparison may run KiCad twice, so a page that is clicked fast must wait its turn.
AT_ONCE = 2


class Sides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a: Side
    b: Side


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    turn = asyncio.Semaphore(AT_ONCE)

    @api.get("/revisions")
    async def revisions(design_path: str) -> dict[str, Any]:
        path = _place_in(engine, design_path, True)
        try:
            found = await asyncio.to_thread(commits, path)
        except GitError as exc:
            return {"commits": [], "why": str(exc)}
        why = "" if found else "no commit holds this design yet"
        return {"commits": [vars(c) for c in found], "why": why}

    @api.post("/compare")
    async def compare(body: Sides) -> Pair:
        async with turn, opened(engine, body.a) as a, opened(engine, body.b) as b:
            found, _ = await compare_sides(engine, a, b, findings=False)
            return Pair(
                comparison=found, before=without_fills(a.design), after=without_fills(b.design)
            )

    @api.post("/findings")
    async def findings(body: Sides) -> FindingChanges:
        async with turn, opened(engine, body.a) as a, opened(engine, body.b) as b:
            found, _ = await compare_sides(engine, a, b)
            return found.findings

    return api
