from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ...models import Design
from ..source import Source
from .desk import desk_for, dump
from .model import SECONDS

if TYPE_CHECKING:
    from ...engine import Engine


class Asked(BaseModel):
    """`build_id` alone means the layout of that build that came nearest."""

    model_config = ConfigDict(extra="forbid")

    source: Source | None = None
    build_id: str | None = None
    machine: str = Field("", max_length=100)
    seconds: float = Field(SECONDS, ge=5, le=600)


class Chosen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer: str = Field(max_length=20)


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    desk = desk_for(engine)

    @api.get("/latest")
    async def latest(source: Annotated[Source, Query()]) -> dict[str, Any] | None:
        job = await desk.latest(source)
        return dump(job) if job else None

    @api.post("")
    async def ask(body: Asked) -> dict[str, Any]:
        if (body.source is None) == (body.build_id is None):
            raise ValueError("name one design: source or build_id")
        return dump(await desk.start(body.source, build_id=body.build_id, machine=body.machine,
                                     seconds=body.seconds))  # fmt: skip

    @api.get("/{job}")
    async def state(job: str) -> dict[str, Any]:
        return dump(desk.get(job))

    @api.post("/{job}/stop")
    async def stop(job: str) -> dict[str, Any]:
        return dump(await desk.stop(job))

    @api.get("/{job}/offer/{offer}")
    def drawing(job: str, offer: str) -> Design:
        return desk.drawing(job, offer)

    @api.post("/{job}/take")
    async def take(job: str, body: Chosen) -> dict[str, Any]:
        return dump(await desk.take(job, body.offer))

    return api
