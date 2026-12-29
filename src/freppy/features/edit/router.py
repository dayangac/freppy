from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ...engine import Conflict
from ..source import Source
from .desk import Desk, picture
from .perform import Refused
from .session import Session, read_op

if TYPE_CHECKING:
    from ...engine import Engine


class Opening(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    fresh: bool = False


class Doing(BaseModel):
    """`at` is the step the page shows; a page that is behind is told so."""

    model_config = ConfigDict(extra="forbid")

    op: dict[str, Any]
    at: int | None = None


class Going(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: int = Field(ge=0)


def desk_of(engine: Engine) -> Desk:
    """One desk for the page and the chat."""
    if not hasattr(engine, "_edit_desk"):
        engine._edit_desk = Desk(engine)
    return engine._edit_desk


def edit_router(engine: Engine) -> APIRouter:
    api = APIRouter()
    desk = desk_of(engine)

    async def change(sid: str, act: Callable[[Session], dict | None]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            session = desk.get(sid)
            with session.lock:
                try:
                    told = act(session) or {}
                except Refused as exc:
                    raise Conflict(str(exc)) from None
                return picture(sid, session) | {"did": told}

        return await asyncio.to_thread(run)

    @api.post("/open")
    async def begin(body: Opening) -> dict[str, Any]:
        try:
            sid, session = await desk.open(body.source, fresh=body.fresh)
        except Refused as exc:
            raise Conflict(str(exc)) from None
        return await asyncio.to_thread(picture, sid, session)

    @api.get("/{sid}")
    async def show(sid: str) -> dict[str, Any]:
        return await change(sid, lambda s: None)

    @api.get("/{sid}/at")
    async def step(sid: str) -> dict[str, int]:
        session = await asyncio.to_thread(desk.get, sid)
        return {"at": session.at, "steps": len(session.entries)}

    @api.post("/{sid}/try")
    async def attempt(sid: str, body: Doing) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            try:
                return desk.get(sid).attempt(read_op(body.op))
            except Refused as exc:
                raise Conflict(str(exc)) from None

        return await asyncio.to_thread(run)

    @api.post("/{sid}/do")
    async def do(sid: str, body: Doing) -> dict[str, Any]:
        def act(session: Session) -> dict:
            if body.at is not None and body.at != session.at:
                raise Refused("This board was changed elsewhere; it was loaded again")
            return session.do(read_op(body.op))

        return await change(sid, act)

    @api.post("/{sid}/undo")
    async def undo(sid: str) -> dict[str, Any]:
        return await change(sid, lambda s: s.undo())

    @api.post("/{sid}/redo")
    async def redo(sid: str) -> dict[str, Any]:
        return await change(sid, lambda s: s.redo())

    @api.post("/{sid}/goto")
    async def goto(sid: str, body: Going) -> dict[str, Any]:
        return await change(sid, lambda s: s.go(body.at))

    return api
