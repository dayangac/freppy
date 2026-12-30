from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from ..source import Source
from .chip import boards
from .model import Ask, Found, Program, Result
from .service import Service

if TYPE_CHECKING:
    from ...engine import Engine


class Asked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    ask: Ask


class Listed(BaseModel):
    found: list[Found]
    boards: list[str]


class Seen(BaseModel):
    program: Program
    text: str


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    service = Service(engine)

    @api.get("/found")
    async def found() -> Listed:
        return Listed(found=await service.found(), boards=boards())

    @api.get("/read")
    async def read(path: Annotated[str, Query(min_length=1, max_length=500)]) -> Seen:
        program, text = await service.read(path)
        return Seen(program=program, text=text)

    @api.post("/compare")
    async def compare(body: Asked) -> Result:
        return await service.compare(body.source, body.ask)

    return api
