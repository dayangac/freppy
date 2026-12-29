from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from ...ingest.kicad_files import locate
from ..edit.origin import fingerprint as of_files
from ..source import Source
from .board import SUFFIXES
from .model import Limits, Strong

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


def limits_of(engine: Engine, source: Source) -> Limits:
    """What the machine and the plan of a build ask for. Nothing for the user's own files."""
    if source.build_id is None:
        return Limits()
    from ...author.ampacity import heavy_pins, net_amps, widths_for
    from ...author.saved import read_plan

    builds = engine.builds
    machine = builds.machine_of(source.build_id, builds.design(source.build_id, source.candidate_id))
    limits = Limits(one_sided=machine.max_layers == 1 or not machine.plated_holes,
                    copper_um=machine.copper_um)  # fmt: skip
    if saved := builds._store(source.build_id).load_plan():
        plan = read_plan(saved, machine).plan
        amps = net_amps(plan, True)
        limits.by_tracks = True
        limits.strong = {
            net: Strong(width=width, amps=amps[net], pins=heavy_pins(plan, net))
            for net, width in widths_for(plan, machine).items() if width > machine.min_track
        }  # fmt: skip
    return limits


def fingerprint(engine: Engine, source: Source) -> str:
    """Changes whenever the board or its rules do."""
    if own := own_board(engine, source):
        return of_files(own)
    design = engine.builds.design(source.build_id, source.candidate_id)
    return hashlib.sha256(design.model_dump_json().encode()).hexdigest()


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
