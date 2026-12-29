from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Response

from ...engine import Engine
from ...models import Model
from ..source import Source
from .desk import desk_for, dump
from .model import Options


class Order(Model):
    source: Source
    options: Options = Options()


def make_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    desk = desk_for(engine)

    @router.post("/look")
    async def look(source: Source) -> dict[str, Any]:
        """What is open on a board, and the previews that were made of it."""
        found = await desk.look(source)
        jobs, old = await asyncio.to_thread(desk.latest, source)
        return {"open": [o.model_dump() for o in found.open], "notes": found.notes,
                "side": found.side, "changed": old and old.model_dump(),
                "jobs": [dump(j) for j in jobs[:10]]}  # fmt: skip

    @router.post("")
    async def start(body: Order) -> dict[str, Any]:
        return dump(await desk.start(body.source, body.options))

    @router.get("/{job}")
    async def state(job: str) -> dict[str, Any]:
        return dump(desk.get(job))

    @router.post("/{job}/stop")
    async def stop(job: str) -> dict[str, Any]:
        return dump(await desk.stop(job))

    @router.post("/{job}/copy")
    async def copy(job: str) -> dict[str, Any]:
        return dump(await asyncio.to_thread(desk.copy, job))

    @router.post("/{job}/version")
    async def version(job: str) -> dict[str, Any]:
        """For a board that freppy built: a new version of the build."""
        return dump(await desk.adopt(job))

    @router.get("/{job}/files.zip")
    async def files(job: str) -> Response:
        name, data = await asyncio.to_thread(desk.pack, job)
        safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "-" for c in name)
        return Response(data, media_type="application/zip", headers={
            "content-disposition": f'attachment; filename="{safe}"',
            "x-content-type-options": "nosniff",
        })  # fmt: skip

    return router
