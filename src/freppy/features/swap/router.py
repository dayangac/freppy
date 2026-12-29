from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from ...parts import use_project
from ..source import Source
from .make import NoRoom
from .model import Ask, Hit, Made, Result, Row
from .parts import search
from .service import Service

if TYPE_CHECKING:
    from ...engine import Engine


class Asked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    ask: Ask


class Wanted(Asked):
    anyway: bool = False


class Listed(BaseModel):
    has_board: bool
    parts: list[Row]


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    service = Service(engine)

    @api.get("/parts")
    async def parts(source: Annotated[Source, Query()]) -> Listed:
        has_board, rows = await service.parts(source)
        return Listed(has_board=has_board, parts=rows)

    @api.get("/search")
    async def find(q: Annotated[str, Query(min_length=2, max_length=100)]) -> list[Hit]:
        use_project(engine.root)
        return await asyncio.to_thread(search, q)

    @api.post("/compare")
    async def compare(body: Asked) -> Result:
        return await service.compare(body.source, body.ask)

    @api.post("/make")
    async def make(body: Wanted) -> Made:
        try:
            return await service.make(body.source, body.ask, body.anyway)
        except NoRoom as exc:
            raise HTTPException(409, str(exc)) from None

    return api
