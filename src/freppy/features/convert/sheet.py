from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field

from ...interfaces import Worker, WorkerError
from ...models import Model, RunConfig
from ...parts import PartError, part_from_datasheet
from ...parts.packages import parse_package
from ...review.fetch import is_pdf
from .errors import ConvertError
from .formats import write
from .model import Component
from .shelf import Shelf

if TYPE_CHECKING:
    from ...engine import Engine

MODEL = "claude-sonnet-5-5"
# What one reading cost in the measured runs, in dollars, rounded outwards.
LOW, HIGH = 0.05, 0.25
UNPROVEN = "read from a datasheet, not confirmed by a person"
MAX_PDF = 25_000_000


class Plan(Model):
    """What reading a datasheet will cost, shown before anything is spent."""

    package: str
    model: str
    low: float = LOW
    high: float = HIGH
    dimensions: list[str]


class Reading(Model):
    file: str
    part: str
    cost: float
    unpriced: bool = False
    quotes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class _Metered:
    """Counts what a worker spent, also when its answer was of no use."""

    def __init__(self, inner: Worker) -> None:
        self.inner, self.cost, self.unpriced = inner, 0.0, False

    async def run(self, *args: Any, **more: Any):
        try:
            reply = await self.inner.run(*args, **more)
        except WorkerError as e:
            self._add(getattr(e, "usage", None))
            raise
        self._add(reply.usage)
        return reply

    def _add(self, usage) -> None:
        if usage:
            self.cost += usage.cost_usd
            self.unpriced |= bool(usage.unpriced)


def need_pdf(content: bytes) -> None:
    if not is_pdf(content):
        raise ConvertError("the file is not a PDF")
    if len(content) > MAX_PDF:
        raise ConvertError(f"the PDF is larger than {MAX_PDF // 1_000_000} MB")


def plan(package: str) -> Plan:
    try:
        wanted = parse_package(package)
    except PartError as e:
        raise ConvertError(str(e)) from None
    return Plan(package=wanted.text, model=MODEL,
                dimensions=[re.sub(r"_", " ", n.name) for n in wanted.needs])  # fmt: skip


async def read(engine: Engine, shelf: Shelf, file: str, package: str) -> Reading:
    """Costs money. The result is a file on the shelf that says it is not confirmed."""
    content, name = await asyncio.to_thread(shelf.get, file)
    need_pdf(content)
    plan(package)
    worker = _Metered(engine.modules.make_worker(RunConfig(model=MODEL, worker="claude-cli")))
    with tempfile.TemporaryDirectory(prefix="convert-") as tmp:
        path = Path(tmp) / "sheet.pdf"
        path.write_bytes(content)
        try:
            shape = await part_from_datasheet(path, package, worker)
        except (PartError, WorkerError) as e:
            raise ConvertError(f"{e} (cost ${worker.cost:.2f})") from None
    shape.source = name
    part = Component(shape=shape, unproven=UNPROVEN, origin="datasheet", openings=False,
                     description=f"{package} from {name}"[:300])  # fmt: skip
    made = await asyncio.to_thread(write, part, "kicad")
    key = await asyncio.to_thread(shelf.put, made.text.encode(), made.filename)
    quotes = [f"page {c.page}: {c.quote}" if c.page else c.quote for c in shape.evidence if c.quote]
    return Reading(
        file=key, part=shape.name, cost=round(worker.cost, 4), unpriced=worker.unpriced,
        quotes=quotes, warnings=shape.warnings,
    )  # fmt: skip
