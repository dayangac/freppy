from __future__ import annotations

import asyncio
import base64
import binascii
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ...author.symbols import SymbolHit, search_symbols
from ...parts import PartHit, search_parts
from . import sheet
from .errors import ConvertError
from .service import Comparison, Converted, Desk, FileView, PartView, Ref
from .sources import MAX_BYTES, SUFFIXES

if TYPE_CHECKING:
    from ...engine import Engine


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dropped(_Body):
    name: str = Field(min_length=1, max_length=300)
    base64: str = Field(max_length=MAX_BYTES * 4 // 3 + 4)


class Show(_Body):
    ref: Ref
    symbol: str | None = Field(None, max_length=300)


class Write(_Body):
    ref: Ref
    format: str = Field(max_length=40)


class Pair(_Body):
    a: Ref
    b: Ref


class Save(_Body):
    ref: Ref
    name: str = Field(min_length=1, max_length=100)
    replace: bool = False
    confirmed: bool = False


class Sheet(_Body):
    file: str = Field(max_length=40)
    package: str = Field(min_length=1, max_length=200)


class SheetFile(BaseModel):
    file: str
    name: str


class Saved(BaseModel):
    source: str
    same_name: str | None = None


def _decode(body: Dropped) -> bytes:
    try:
        return base64.b64decode(body.base64, validate=True)
    except binascii.Error:
        raise ConvertError("the file did not arrive whole") from None


def make_router(engine: Engine) -> APIRouter:
    router = APIRouter()
    desk = Desk(engine)
    # Two readings at once would spend twice before anybody saw the first price.
    paid = asyncio.Lock()

    async def work(call, *args) -> Any:
        return await asyncio.to_thread(call, *args)

    @router.get("")
    async def about() -> dict[str, Any]:
        return {"files": list(SUFFIXES)}

    @router.get("/search")
    async def search(q: str = Query("", max_length=200), limit: int = Query(30, ge=1, le=100)
                     ) -> list[PartHit]:  # fmt: skip
        return await work(search_parts, q, limit)

    @router.get("/symbols")
    async def symbols(q: str = Query("", max_length=200)) -> list[SymbolHit]:
        return await work(search_symbols, q, 12)

    @router.post("/file")
    async def file(body: Dropped) -> FileView:
        return await work(desk.add, _decode(body), body.name)

    @router.post("/part")
    async def part(body: Show) -> PartView:
        return await work(desk.view, body.ref, body.symbol)

    @router.post("/write")
    async def write(body: Write) -> Converted:
        return await work(desk.convert, body.ref, body.format)

    @router.post("/compare")
    async def compare(body: Pair) -> Comparison:
        return await work(desk.compare, body.a, body.b)

    @router.post("/save")
    async def save(body: Save) -> Saved:
        source = await work(desk.save, body.ref, body.name, body.replace, body.confirmed)
        return Saved(source=source, same_name=await work(desk.shelf.library_twin, body.name))

    @router.post("/sheet/file")
    async def sheet_file(body: Dropped) -> SheetFile:
        content = _decode(body)
        sheet.need_pdf(content)
        return SheetFile(file=await work(desk.shelf.put, content, body.name), name=body.name)

    @router.post("/sheet/plan")
    async def sheet_plan(body: Sheet) -> sheet.Plan:
        return sheet.plan(body.package)

    @router.post("/sheet/read")
    async def sheet_read(body: Sheet) -> sheet.Reading:
        if paid.locked():
            raise ConvertError("another datasheet is being read; wait for it")
        async with paid:
            return await sheet.read(engine, desk.shelf, body.file, body.package)

    return router
