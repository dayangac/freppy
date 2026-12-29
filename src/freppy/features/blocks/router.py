from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from ...engine.errors import NotFound
from .expand import expand
from .library import BlockError, get_block, load_blocks, read_board, read_record, status_of
from .model import Block, Param

if TYPE_CHECKING:
    from ...engine import Engine


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: dict[str, float] = Field(default_factory=dict, max_length=8)


class Settled(BaseModel):
    """The values that follow from the parameters, or why these parameters cannot be had."""

    problem: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    ports: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Row(BaseModel):
    id: str
    title: str
    about: str
    group: str
    status: str
    ports: list[str]
    params: dict[str, Param]
    parts: int


def _block(name: str) -> Block:
    try:
        return get_block(name)
    except BlockError as e:
        raise NotFound(str(e)) from None


def settled(block: Block, params: dict[str, float]) -> Settled:
    try:
        placed = expand(block, "B1", params, set())
    except BlockError as e:
        return Settled(problem=str(e))
    values = {p.ref: p.value for p in placed.parts}
    return Settled(
        values={own: values[real] for own, real in placed.refs.items()},
        ports={n: p.model_dump(exclude={"pins"}) for n, p in placed.ports.items()},
    )


def router(engine: Engine) -> APIRouter:
    api = APIRouter()

    @api.get("/list")
    async def listing() -> list[Row]:
        return [
            Row(
                id=b.id, title=b.title, about=b.about, group=b.group, status=status_of(b),
                ports=list(b.ports), params=b.params, parts=len(b.parts),
            )
            for b in load_blocks().values()
        ]  # fmt: skip

    @api.get("/block/{name}")
    async def one(name: str) -> dict[str, Any]:
        block = _block(name)
        record = read_record(block)
        return {
            "block": block.model_dump(mode="json"),
            "status": status_of(block),
            "record": record and record.model_dump(mode="json", exclude={"digest"}),
            "board": read_board(block) is not None,
            "settled": settled(block, {}),
        }

    @api.post("/block/{name}/settle")
    async def settle(name: str, body: Params) -> Settled:
        return settled(_block(name), body.params)

    @api.get("/block/{name}/board")
    async def board(name: str) -> Response:
        packed = read_board(_block(name))
        if packed is None:
            raise NotFound("this version of the block has no checked board yet")
        return Response(packed, media_type="application/json", headers={"Content-Encoding": "gzip"})

    return api
