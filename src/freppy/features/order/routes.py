from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from ...export import ExportError
from ...ingest import IngestError
from ...machine import list_machines
from ..source import Source
from .board import Origin, find
from .makers import get_maker
from .model3d import ModelInfo
from .ready import MachineResult, compare_machines
from .service import Order, desk_for

if TYPE_CHECKING:
    from ...engine import Engine


class SetTurn(BaseModel):
    """`added`: degrees counter-clockwise on top of KiCad's angle; null forgets it."""

    model_config = ConfigDict(extra="forbid")
    maker: str
    ref: str = Field(max_length=100)
    added: float | None = Field(None, ge=-360, le=360)


def make_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    desk = desk_for(engine.root)

    # A query model that forbids extra fields would refuse `maker` beside it.
    async def origin(
        design_path: str | None = None,
        run_id: str | None = None,
        version: Literal["original", "repaired"] = "original",
        build_id: str | None = None,
        candidate_id: str | None = None,
    ) -> Origin:
        given = {"design_path": design_path, "run_id": run_id, "version": version,
                 "build_id": build_id, "candidate_id": candidate_id}  # fmt: skip
        return await find(engine, Source(**given))

    wanted = Depends(origin)

    async def work(call, *args) -> Any:
        try:
            return await asyncio.to_thread(call, *args)
        except (IngestError, ExportError) as exc:
            raise ValueError(str(exc)) from exc

    @router.get("")
    async def order(maker: str = "jlcpcb", board: Origin = wanted) -> Order:
        return await work(desk.order, board, get_maker(maker))

    @router.get("/files")
    async def files(order: str, maker: str = "jlcpcb", board: Origin = wanted) -> Response:
        name, content = await work(desk.zip, board, get_maker(maker), order)
        head = {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(content, media_type="application/zip", headers=head)

    @router.get("/drawing")
    async def drawing(layer: str, maker: str = "jlcpcb", board: Origin = wanted) -> dict[str, Any]:
        return await work(desk.drawing, board, get_maker(maker), layer)

    @router.post("/turn")
    async def turn(body: SetTurn, board: Origin = wanted) -> Order:
        maker = get_maker(body.maker)
        await work(desk.set_turn, board, maker, body.ref, body.added)
        return await work(desk.order, board, maker)

    @router.get("/model")
    async def model(board: Origin = wanted) -> FileResponse:
        path, _ = await work(desk.model, board)
        return FileResponse(path, media_type="model/gltf-binary")

    @router.get("/model/parts")
    async def parts(board: Origin = wanted) -> ModelInfo:
        return (await work(desk.model, board))[1]

    @router.get("/makers")
    async def makers(board: Origin = wanted) -> list[MachineResult]:
        return await work(compare_machines, board.design, list_machines())

    return router
