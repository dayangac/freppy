from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from ...checks.circuit import Circuit
from ...models import Design, PartFacts
from ..bringup.known import design_and_facts
from ..source import Source
from .chip import oracle, table_named, table_of, text_of
from .compare import Match, controllers, without_chip
from .files import SKIP, ReadError
from .model import Ask, Found, Program, Result
from .read import read
from .text import requirement

if TYPE_CHECKING:
    from ...engine import Engine

_PY = re.compile(r"^\s*(?:from|import)\s+(?:machine|board|digitalio|pyb)\b", re.MULTILINE)
MOST_FOUND, MOST_DIRS = 200, 4000


def find(root: Path) -> list[Found]:
    """Firmware projects below the folder, without reading all of their code."""
    found: list[Found] = []
    root = root.resolve()
    for count, (here, dirs, files) in enumerate(os.walk(root, followlinks=False)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        if count > MOST_DIRS or len(found) >= MOST_FOUND:
            break
        kind, path = _kind(Path(here), files), Path(here)
        if kind:
            found.append(Found(path=path.relative_to(root).as_posix(), kind=kind))
            dirs[:] = []
    return found


def _kind(here: Path, files: list[str]) -> str:
    if "platformio.ini" in files:
        return "PlatformIO"
    if any(f.endswith(".ioc") for f in files):
        return "STM32CubeMX"
    if any(f.endswith((".ino", ".pde")) for f in files):
        return "Arduino"
    if any(f.endswith(".overlay") for f in files):
        return "Zephyr"
    if "sdkconfig" in files or "sdkconfig.defaults" in files:
        return "ESP-IDF"
    for name in ("main.py", "code.py", "boot.py"):
        if name in files and _PY.search(_head(here / name)):
            return "MicroPython" if "machine" in _head(here / name) else "Python"
    if "CMakeLists.txt" in files:
        text = _head(here / "CMakeLists.txt")
        if "pico_sdk" in text:
            return "Pico SDK"
        if "IDF_PATH" in text:
            return "ESP-IDF"
    return ""


def _head(path: Path) -> str:
    if path.is_symlink():
        return ""
    try:
        with path.open("rb") as f:
            return f.read(20_000).decode("utf-8", errors="replace")
    except OSError:
        return ""


def compare(root: Path, design: Design, facts: dict[str, PartFacts], ask: Ask) -> Result:
    program = read(root, ask.path)
    c = Circuit(design, facts)
    found = controllers(c)
    chosen = [x for x in found if x[0].ref == ask.ref] if ask.ref else found
    if ask.board and table_named(ask.board) is None:
        raise ReadError(f"no pin table is stored here for the board {ask.board}")
    if len(chosen) != 1:
        return without_chip(program, c, ask.ref)
    if program.programs:
        text = f"There are {len(program.programs)} programs in this folder. Name one of them."
        result = without_chip(program, c, None)
        result.headline = result.reasons[0].text = text
        return result
    part, family = chosen[0]
    board = ask.board or program.board
    table = table_of(part) or (table_named(board) if board else None)
    # Which branches of an #ifdef count depends on the chip.
    program = read(root, ask.path, oracle(program.chip or text_of(part), table))
    result = Match(design, facts, part, family, program, ask.board).run()
    result.chips = [_chip(p) for p, _ in found]
    return result


def _chip(part):
    from .model import Chip

    return Chip(ref=part.ref, value=part.mpn or part.value)


class Service:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def found(self) -> list[Found]:
        return await asyncio.to_thread(find, self.engine.root)

    async def read(self, path: str) -> tuple[Program, str]:
        program = await asyncio.to_thread(read, self.engine.root, path)
        return program, requirement(program)

    async def compare(self, source: Source, ask: Ask) -> Result:
        design, facts = await design_and_facts(self.engine, source)
        return await asyncio.to_thread(compare, self.engine.root, design, facts, ask)
