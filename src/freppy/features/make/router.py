from __future__ import annotations

import asyncio
import io
import re
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict

from ...engine import Engine, NotFound
from ..source import Source, load_source
from .job import Made, make
from .setup import CUT_TOOLS, MACHINES, MODS, SOURCES, TRACE_TOOLS, Setup, make_setup

TYPES = {".png": "image/png", ".nc": "text/plain", ".rml": "text/plain", ".txt": "text/plain"}


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    setup: dict[str, Any] = {}


def folder(engine: Engine) -> Path:
    return engine.root / ".freppy" / "make"


def make_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    # One board at a time, because each uses a few hundred megabytes for some seconds.
    turn = asyncio.Semaphore(1)

    @router.get("/options")
    async def options() -> dict[str, Any]:
        return {
            "mods": MODS,
            "machines": [{"id": k, **m.model_dump()} for k, m in MACHINES.items()],
            "tools": [{"id": k, **t.model_dump()} for k, t in TRACE_TOOLS.items()],
            "cutters": [{"id": k, **t.model_dump()} for k, t in CUT_TOOLS.items()],
            "defaults": Setup().model_dump(),
            "sources": SOURCES,
        }

    @router.post("")
    async def order(body: Order) -> Made:
        setup = make_setup(**body.setup)
        design = await load_source(engine, body.source)
        async with turn:
            return await asyncio.to_thread(make, design, setup, folder(engine))

    def find(job: str) -> tuple[Path, Made]:
        place = folder(engine) / job
        if not re.fullmatch(r"[0-9a-f]{16}", job) or not (place / "made.json").is_file():
            raise NotFound("these files are gone; make them again")
        return place, Made.model_validate_json((place / "made.json").read_bytes())

    def send(name: str, data: bytes, kind: str) -> Response:
        return Response(data, media_type=kind, headers={
            "content-disposition": f'attachment; filename="{name}"',
            "x-content-type-options": "nosniff",
        })  # fmt: skip

    @router.get("/{job}/files.zip")
    async def everything(job: str) -> Response:
        place, made = find(job)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
            for path in sorted(place.iterdir()):
                if path.name != "made.json":
                    pack.write(path, path.name)
        stem = made.files[0].name.split("-traces-")[0]
        return send(f"{stem}-make.zip", out.getvalue(), "application/zip")

    @router.get("/{job}/files/{name}")
    async def one(job: str, name: str) -> Response:
        place, made = find(job)
        if name not in {f.name for f in made.files}:
            raise NotFound(f"there is no file {name}")
        return send(name, (place / name).read_bytes(), TYPES[Path(name).suffix])

    return router
