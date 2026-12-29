from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from ...models import Model
from .model import Block

DATA = Path(__file__).parent / "data"
RECORDS = Path(__file__).parent / "records"
Status = Literal["draft", "checked by code", "checked by a person", "built and measured"]


class CheckLine(Model):
    check: str
    result: Literal["passed", "failed", "not checked"]
    detail: str = ""


class Record(Model):
    """What was found out about one exact version of a block.

    Code writes `lines`. Only a person fills in `person` and `measured`.
    """

    digest: str
    checked_on: str = ""
    kicad: str = ""
    lines: list[CheckLine] = Field(default_factory=list)
    person: str = Field("", description="who read the circuit against its sources, and when")
    measured: str = Field("", description="which board was built and measured, and when")

    @property
    def passed(self) -> bool:
        return bool(self.lines) and all(x.result == "passed" for x in self.lines)


class BlockError(ValueError):
    pass


def digest(block: Block) -> str:
    text = json.dumps(block.model_dump(mode="json"), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def read_block(path: Path) -> Block:
    try:
        block = Block.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise BlockError(f"{path.name}: {where} {first['msg']}") from None
    if block.id != path.stem:
        raise BlockError(f"{path.name}: the id is {block.id!r}, so the file must have that name")
    return block


@cache
def load_blocks() -> dict[str, Block]:
    return {p.stem: read_block(p) for p in sorted(DATA.glob("*.json"))}


def get_block(name: str) -> Block:
    return find_block(load_blocks(), name)


def find_block(blocks: dict[str, Block], name: str) -> Block:
    """The block with this id, or the only one with this title."""
    if name in blocks:
        return blocks[name]
    wanted = name.strip().casefold()
    found = [b for b in blocks.values() if wanted in (b.id.casefold(), b.title.casefold())]
    if len(found) == 1:
        return found[0]
    if found:
        raise BlockError(f"{name!r} fits {' and '.join(b.id for b in found)}; send the id")
    raise BlockError(f"there is no block {name!r}. Use one of these ids: {', '.join(blocks)}")


def read_record(block: Block) -> Record | None:
    """The record of exactly this version; a changed block starts again as a draft."""
    path = RECORDS / f"{block.id}.json"
    if not path.is_file():
        return None
    record = Record.model_validate_json(path.read_text(encoding="utf-8"))
    return record if record.digest == digest(block) else None


def read_board(block: Block) -> bytes | None:
    """The layout of this version that KiCad accepted, as packed design JSON."""
    path = RECORDS / f"{block.id}.board.json.gz"
    return path.read_bytes() if read_record(block) and path.is_file() else None


def status_of(block: Block) -> Status:
    record = read_record(block)
    if record is None or not record.passed:
        return "draft"
    if record.measured:
        return "built and measured"
    return "checked by a person" if record.person else "checked by code"
