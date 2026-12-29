from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ...engine import Conflict
from ..source import Source
from .clean import rated, tidy
from .desk import Desk, picture
from .origin import has_changed
from .perform import Refused
from .save import kicad_fill, losses, save_build, save_copy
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


class Saving(BaseModel):
    """`keep` saves edits of a board file that has changed since, as a copy of the older board."""

    model_config = ConfigDict(extra="forbid")

    keep: bool = False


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
    fills = threading.Semaphore(2)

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
        await asyncio.to_thread(session.settle)
        return await asyncio.to_thread(picture, sid, session)

    @api.get("/{sid}")
    async def show(sid: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            session = desk.get(sid)
            session.settle()
            return picture(sid, session)

        return await asyncio.to_thread(run)

    @api.get("/{sid}/at")
    async def step(sid: str) -> dict[str, int | bool]:
        def run() -> dict[str, int | bool]:
            session = desk.get(sid)
            return {"at": session.at, "steps": len(session.entries), "changed": has_changed(session)}

        return await asyncio.to_thread(run)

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

    @api.post("/{sid}/refill")
    async def refill(sid: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            session = desk.get(sid)
            with fills:
                try:
                    session.refill(kicad_fill(engine, session))
                except Refused as exc:
                    raise Conflict(str(exc)) from None
            return picture(sid, session)

        return await asyncio.to_thread(run)

    @api.post("/{sid}/clean")
    async def clean(sid: str) -> dict[str, Any]:
        """A proposal; nothing changes until the page does its `op`."""

        def run() -> dict[str, Any]:
            session = desk.get(sid)
            with session.lock:
                at, state = session.at, session.state()
            before = rated(state, session.ctx)
            try:
                found = tidy(state, session.ctx, session.wishes)
            except Refused as exc:
                raise Conflict(str(exc)) from None
            told = {"at": at, "before": {"score": before[0], "metrics": before[1]}, "after": None}
            if found:
                session.offer(at, found)
                told |= {
                    "after": {"score": found.score, "metrics": found.metrics},
                    "finished": found.verdict.finished, "notes": found.done.notes,
                    "design": found.done.state.design,
                    "moved": [r for r in state.frames
                              if found.done.state.place(r) != state.place(r)],
                }  # fmt: skip
            return told

        return await asyncio.to_thread(run)

    @api.post("/{sid}/clean/take")
    async def take(sid: str) -> dict[str, Any]:
        return await change(sid, lambda s: s.accept())

    @api.get("/{sid}/loss")
    async def loss(sid: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if desk.source(sid).build_id:
                return {"way": "version", "notes": []}
            try:
                return losses(engine, desk.get(sid))
            except Refused as exc:
                raise Conflict(str(exc)) from None

        return await asyncio.to_thread(run)

    @api.post("/{sid}/save")
    async def save(sid: str, body: Saving | None = None) -> dict[str, Any]:
        """A build gets a child version, a design of the user a copy beside it."""
        session, source = await asyncio.to_thread(desk.get, sid), desk.source(sid)
        try:
            if source.build_id:
                made = save_build(engine, session, source.build_id, source.candidate_id)
                return {"build_id": made}
            return await asyncio.to_thread(save_copy, engine, session, keep=bool(body and body.keep))
        except Refused as exc:
            raise Conflict(str(exc)) from None

    return api
