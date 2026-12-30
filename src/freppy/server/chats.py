from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

from fastapi import APIRouter, Header, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from ..chat import Chats
from ..chat.pointed import Pointed
from ..engine import Engine
from ..engine.fills import without_fills
from ..models import Chat, ChatConfig, ChatEvent, Design


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateChat(Body):
    config: ChatConfig | None = None
    design_path: str | None = None
    run_id: str | None = None
    build_id: str | None = None


class ChangeChat(Body):
    title: str | None = None
    config: ChatConfig | None = None
    design_path: str | None = None


class Message(Body):
    text: str
    about: Pointed | None = None


def chat_router(
    chats: Chats, frames: Callable[[AsyncIterator[ChatEvent]], AsyncIterator[str]]
) -> APIRouter:
    """`frames` turns events into server-sent text, as for runs and builds."""
    router = APIRouter(prefix="/api/chats")

    @router.get("")
    async def listing() -> list[Chat]:
        return chats.listing()

    @router.post("")
    async def create(body: CreateChat | None = None) -> Chat:
        body = body or CreateChat()
        return chats.create(
            body.config, body.design_path, run_id=body.run_id, build_id=body.build_id
        )

    @router.get("/{chat_id}")
    async def get(chat_id: str) -> Chat:
        return chats.get(chat_id)

    @router.patch("/{chat_id}")
    async def change(chat_id: str, body: ChangeChat) -> Chat:
        return chats.update(chat_id, {name: getattr(body, name) for name in body.model_fields_set})

    @router.delete("/{chat_id}", status_code=204)
    async def delete(chat_id: str) -> None:
        chats.delete(chat_id)

    @router.post("/{chat_id}/messages")
    async def send(chat_id: str, body: Message) -> Chat:
        return chats.send(chat_id, body.text, about=body.about)

    @router.post("/{chat_id}/stop")
    async def stop(chat_id: str) -> Chat:
        return await chats.stop(chat_id)

    @router.get("/{chat_id}/events")
    async def events(
        chat_id: str, after: int = 0, last_event_id: str | None = Header(None)
    ) -> Response:
        if last_event_id is not None and last_event_id.isdecimal():
            after = max(after, int(last_event_id))
        chats.get(chat_id)
        return StreamingResponse(
            frames(chats.subscribe(chat_id, after)),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return router


def design_router(engine: Engine) -> APIRouter:
    router = APIRouter()

    @router.get("/api/designs/design")
    async def design(path: str, fills: bool = False) -> Design:
        source = engine.resolve_design(path)
        try:
            found = await asyncio.to_thread(engine.modules.load, source)
        except Exception as exc:
            raise ValueError(f"the design cannot be read: {exc}") from exc
        return found if fills else without_fills(found)

    return router
