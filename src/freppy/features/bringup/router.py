from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from ..source import Source
from .headers import FORMATS, make
from .markdown import markdown
from .model import Entry
from .page import Paper, page
from .service import Service, State, View

if TYPE_CHECKING:
    from ...engine import Engine


class Entered(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    digest: str = Field(max_length=64)
    step: str = Field(max_length=400)
    done: bool = False
    value: float | None = Field(None, allow_inf_nan=False)


def _file(text: str, kind: str, name: str) -> Response:
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
    }
    return Response(text, media_type=f"{kind}; charset=utf-8", headers=headers)


def router(engine: Engine) -> APIRouter:
    api = APIRouter()
    service = Service(engine)

    @api.get("/sheet")
    async def sheet(source: Annotated[Source, Query()]) -> View:
        return await service.view(source)

    @api.post("/entry")
    async def entry(body: Entered) -> State:
        return await service.enter(
            body.source, body.step, Entry(done=body.done, value=body.value), body.digest
        )

    @api.post("/clear")
    async def clear(source: Source) -> None:
        await service.clear(source)

    @api.get("/print/{paper}")
    async def printed(paper: Paper, source: Annotated[Source, Query()]) -> Response:
        made, design = await service.sheet(source)
        return Response(
            page(made, design, service.entries(source).read(), paper),
            media_type="text/html; charset=utf-8",
        )

    @api.get("/markdown")
    async def as_markdown(source: Annotated[Source, Query()]) -> Response:
        made, _ = await service.sheet(source)
        return _file(markdown(made, service.entries(source).read()), "text/markdown", "bringup.md")

    @api.get("/pins/{kind}")
    async def pins(
        kind: Literal["c", "arduino", "micropython", "csv"], source: Annotated[Source, Query()]
    ) -> Response:
        made, _ = await service.sheet(source)
        name, media, _ = FORMATS[kind]
        return _file(make(kind, made.controllers, made.name), media, name)

    return api
