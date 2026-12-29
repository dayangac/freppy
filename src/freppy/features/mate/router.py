from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ..source import Source
from .model import Fit, Overview
from .service import Service, held
from .things import MOST_TEXT

if TYPE_CHECKING:
    from ...engine import Engine


class Asked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    ref: str = Field(max_length=40)
    thing: str | None = Field(None, max_length=40)
    pins: str | None = Field(None, max_length=MOST_TEXT)
    gives: bool = False
    variant: str | None = Field(None, max_length=40)
    side: Literal["top", "bottom"] | None = None


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    service = Service(engine)

    @api.get("/plugs")
    async def plugs(source: Annotated[Source, Query()]) -> Overview:
        return await service.overview(source)

    @api.post("/fit")
    async def fits(body: Asked) -> Fit:
        bench = await service.bench(body.source)
        return await asyncio.to_thread(
            held, bench, body.ref, body.thing, body.pins, body.variant, body.side, body.gives
        )

    return api
