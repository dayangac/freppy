from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from ...engine.errors import NotFound
from .watcher import Watch, WatchState, watches

if TYPE_CHECKING:
    from ...engine import Engine

PING_SECONDS = 15.0


class Switch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    design_path: str
    on: bool


async def _frames(watch: Watch) -> AsyncIterator[str]:
    states = watch.states()
    pending: asyncio.Task | None = None
    try:
        while True:
            pending = pending or asyncio.ensure_future(anext(states))
            done, _ = await asyncio.wait([pending], timeout=PING_SECONDS)
            if not done:
                yield ": ping\n\n"
                continue
            task, pending = pending, None
            try:
                yield f"data: {task.result().model_dump_json()}\n\n"
            except StopAsyncIteration:
                return
    finally:
        if pending:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await states.aclose()


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    known = watches(engine)

    @api.get("")
    async def listing() -> list[WatchState]:
        """Every design that is watched, also one that is gone."""
        return [w.state for w in known.known.values() if w.active]

    @api.get("/state")
    async def state(design_path: str) -> WatchState:
        watch = known.get(design_path)
        return watch.state if watch else WatchState(design_path=design_path, status="stopped")

    @api.post("/switch")
    async def switch(body: Switch) -> WatchState:
        if body.on:
            return known.start(body.design_path).state
        await known.stop(body.design_path)
        return WatchState(design_path=body.design_path, status="stopped")

    @api.get("/events")
    async def events(design_path: str) -> StreamingResponse:
        watch = known.get(design_path)
        if watch is None:
            raise NotFound("this design is not being watched")
        return StreamingResponse(
            _frames(watch),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return api
