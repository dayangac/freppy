from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, Response

from ...export import ExportError
from ...ingest import IngestError
from ..source import Source
from .service import Origin, Proof, View, desk_for, find

if TYPE_CHECKING:
    from ...engine import Engine

# A drawing may start KiCad four times, so a page that is clicked fast must wait its turn.
AT_ONCE = 2


def make_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    desk = desk_for(engine.root)
    turn = asyncio.Semaphore(AT_ONCE)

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
        async with turn:
            try:
                return await asyncio.to_thread(call, *args)
            except (IngestError, ExportError) as exc:
                raise ValueError(str(exc)) from exc

    @router.get("")
    async def view(of: Origin = wanted) -> View:
        return await work(desk.view, of)

    @router.get("/sheet")
    async def sheet(index: int = 0, of: Origin = wanted) -> dict[str, Any]:
        return await work(desk.sheet, of, index)

    @router.get("/proof")
    async def proof(of: Origin = wanted) -> Proof:
        return await work(desk.proof, of)

    @router.get("/files")
    async def files(of: Origin = wanted) -> Response:
        made = await work(desk.project, of)
        head = {"Content-Disposition": f'attachment; filename="{made.name}-kicad.zip"'}
        return Response(made.zipped(), media_type="application/zip", headers=head)

    return router
