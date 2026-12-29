from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response

from ..engine import Engine, NotFound
from ..engine.stages import source_hash
from ..frep import BoardField, from_design
from ..frep.view import field_map, part_field, picture, program
from ..models import Design, FieldMap, FieldProgram, PartField

KEEP = 8


@dataclass(frozen=True)
class Board:
    digest: str
    design: Design
    field: BoardField


class Kept(OrderedDict):
    """The last few results by key."""

    def get_or(self, key: Any, make: Callable[[], Any]) -> Any:
        found = self.pop(key, None)
        self[key] = found = make() if found is None else found
        while len(self) > KEEP:
            self.popitem(last=False)
        return found


def _box(text: str | None) -> tuple[float, float, float, float] | None:
    if text is None:
        return None
    try:
        x0, y0, x1, y1 = map(float, text.split(","))
    except ValueError:
        raise ValueError("box must be x0,y0,x1,y1 in millimetres") from None
    return x0, y0, x1, y1


def field_router(engine: Engine) -> APIRouter:
    router = APIRouter(prefix="/api/fields")
    # Used only on the event loop, so that no lock is needed.
    files, boards, maps = Kept(), Kept(), Kept()

    async def keep(shelf: Kept, key: Any, make: Callable[..., Any], *args: Any) -> Any:
        if key not in shelf:
            made = await asyncio.to_thread(make, *args)
            return shelf.get_or(key, lambda: made)
        return shelf.get_or(key, lambda: None)

    def load(source) -> Design:
        try:
            return engine.modules.load(source)
        except Exception as exc:
            raise ValueError(f"the design cannot be read: {exc}") from exc

    async def find(
        design_path: str | None = None,
        run_id: str | None = None,
        version: Literal["original", "repaired"] = "original",
        build_id: str | None = None,
        candidate_id: str | None = None,
    ) -> Board:
        if sum(name is not None for name in (design_path, run_id, build_id)) != 1:
            raise ValueError("name one design: design_path, run_id or build_id")
        if (build_id is None) != (candidate_id is None):
            raise ValueError("build_id and candidate_id belong together")
        if run_id is not None:
            design = await asyncio.to_thread(engine.design, run_id, version, fills=True)
        elif build_id is not None:
            design = await asyncio.to_thread(engine.builds.design, build_id, candidate_id)
        else:
            source = engine.resolve_design(design_path)
            key = source, await asyncio.to_thread(source_hash, source)
            design = await keep(files, key, load, source)
        if design.board is None:
            raise NotFound("this design has no board")
        digest = hashlib.sha256(design.model_dump_json().encode()).hexdigest()
        return await keep(boards, digest, lambda: Board(digest, design, from_design(design)))

    wanted = Depends(find)

    @router.get("")
    async def fields(
        layer: str | None = None,
        px: int = 900,
        machine: str | None = None,
        board: Board = wanted,
    ) -> FieldMap:
        gap = None
        if machine is not None:
            gaps = {m.name: m.min_gap for m in engine.modules.list_machines()}
            if machine not in gaps:
                raise ValueError(f"unknown machine: {machine}")
            gap = gaps[machine]
        if layer is None:
            if not board.field.layers:
                raise NotFound("this board has no copper layer")
            layer = board.field.layers[0]
        found = await keep(maps, (board.digest, layer, px), field_map, board.field, layer, px)
        return found.model_copy(update={"min_gap": gap})

    @router.get("/picture")
    async def image(
        px: int = 900,
        box: str | None = None,
        layers: str | None = None,
        fills: bool = False,
        board: Board = wanted,
    ) -> Response:
        names = None if layers is None else [name for name in layers.split(",") if name]
        content, covered = await asyncio.to_thread(
            picture, board.field, px, _box(box), names, fills
        )
        where = ",".join(f"{v:.6f}" for v in covered)
        return Response(content, media_type="image/png", headers={"X-Box": where})

    @router.get("/program")
    async def lines(board: Board = wanted) -> FieldProgram:
        return await asyncio.to_thread(program, board.field)

    @router.get("/part")
    async def part(ref: str, board: Board = wanted) -> PartField:
        if not any(c.ref == ref for c in board.field.copper):
            raise NotFound(f"{ref} has no copper on this board")
        footprint = next((p.footprint for p in board.design.parts if p.ref == ref), None)
        return await asyncio.to_thread(part_field, board.field, ref, footprint)

    return router
