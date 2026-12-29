from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from ...ingest.kicad_files import locate
from ..source import Source
from .board import SUFFIXES

if TYPE_CHECKING:
    from ...engine import Engine


def board_file(path: Path) -> Path:
    """The KiCad board that a design path means."""
    project = locate(path)
    if project is None or not project.board:
        raise ValueError("Finish works on KiCad boards, and this design has no board file")
    return project.board


def own_board(engine: Engine, source: Source) -> Path | None:
    """The user's file behind a design, or None if freppy made the board itself."""
    if source.design_path is not None:
        return board_file(engine.resolve_design(source.design_path))
    if source.run_id is not None:
        path = engine.resolve_design(engine.get(source.run_id).design_path, confine=False)
        return board_file(path)
    return None


async def fetch(engine: Engine, source: Source, folder: Path) -> Path:
    """Copy the board of any design into `folder`, with its rules."""
    folder.mkdir(parents=True, exist_ok=True)
    if source.design_path is not None or (source.run_id and source.version == "original"):
        board = own_board(engine, source)
        for suffix in SUFFIXES:
            if board.with_suffix(suffix).is_file():
                shutil.copyfile(board.with_suffix(suffix), folder / f"{board.stem}{suffix}")
        return folder / board.name
    from ..order.board import find

    origin = await find(engine, source)
    target = folder / "board.kicad_pcb"
    origin.write(target)
    return target
