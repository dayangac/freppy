from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ...author.copper import WIRE_LINK
from ...ingest import load
from ...ingest.kicad_files import KicadProject, locate
from ...machine import with_layers
from ...machine.shapes import copper_layers
from ...models import Design, Machine, Part

if TYPE_CHECKING:
    from ...engine import Engine
    from ...models import Build, Run
    from ..source import Source

MAX_BOARD = 100_000_000
MAX_MODEL = 50_000_000
RULES = (".kicad_pro", ".kicad_dru")
_MODEL = re.compile(r'\(model\s+"\$\{KIPRJMOD\}/((?:[^"\\]|\\.)*)"')


@dataclass
class Origin:
    """The board that is ordered. `design` is what freppy holds, `write` puts the file somewhere.

    `key` is set when `write` has to make the file anew: KiCad gives each copy other ids.
    """

    design: Design
    write: Callable[[Path], None]
    folder: Path | None = None
    key: str = ""
    layers: int = 2
    build: Build | None = None
    run: Run | None = None
    plan: dict | None = None
    machine: Machine | None = None
    project: KicadProject | None = None
    notes: list[str] = field(default_factory=list)


def _copy(board: Path) -> Callable[[Path], None]:
    def write(target: Path) -> None:
        if board.stat().st_size > MAX_BOARD:
            raise ValueError("the board file is too large")
        shutil.copyfile(board, target)
        for suffix in RULES:
            if (rules := board.with_suffix(suffix)).is_file():
                shutil.copyfile(rules, target.with_suffix(suffix))

    return write


def _export(engine: Engine, design: Design, machine: Machine) -> Callable[[Path], None]:
    def write(target: Path) -> None:
        from ...engine.drc import export

        with tempfile.TemporaryDirectory(prefix="order-") as tmp:
            path = Path(tmp) / "out" / "board.kicad_pcb"
            export(engine.modules, design, path, machine)
            _copy(path)(target)

    return write


def _key(design: Design, machine: Machine) -> str:
    text = design.model_dump_json() + machine.model_dump_json()
    return hashlib.sha256(text.encode()).hexdigest()


def _need_board(design: Design) -> None:
    if design.board is None:
        from ...engine import NotFound

        raise NotFound("this design has no board")


def _stack(design: Design) -> int:
    count = len(copper_layers(design.board))
    if count not in (1, 2, 4):
        raise ValueError(f"the board has {count} copper layers; order files cover 1, 2 and 4")
    return count


def _machine_for(engine: Engine, name: str, layers: int) -> Machine:
    machine = engine.modules.get_machine(name)
    try:
        return with_layers(machine, layers)
    except ValueError:
        return machine


def _with_links(design: Design) -> Design:
    """A KiCad file does not say that a wire link joins its two pads."""

    def whole(part: Part) -> Part:
        nets = {p.net for p in part.pins}
        if part.value != WIRE_LINK or part.joined or len(nets) != 1 or None in nets:
            return part
        return part.model_copy(update={"joined": [[p.number for p in part.pins]]})

    return design.model_copy(update={"parts": [whole(p) for p in design.parts]})


def _one_layer(design: Design) -> bool:
    """Only one-layer layouts get wire links, and their file has a second, empty copper layer."""
    board = design.board
    used = {t.layer for t in board.tracks} | {
        n for z in board.zones if not z.keepout for n in z.layers
    }
    return any(p.value == WIRE_LINK for p in design.parts) and not board.vias and len(used) == 1


def of_file(engine: Engine, path: Path, design: Design, **more) -> Origin:
    _need_board(design)
    design = _with_links(design)
    layers = _stack(design)
    if layers == 2 and _one_layer(design):
        layers = 1
    project = locate(path) if design.format == "kicad" else None
    if project and project.board:
        return Origin(design, _copy(project.board), project.board.parent, "", layers,
                      project=project, **more)  # fmt: skip
    machine = _machine_for(engine, "generic-fab", layers)
    return Origin(
        design, _export(engine, design, machine), None, _key(design, machine), layers, **more
    )


def of_build(engine: Engine, build_id: str, candidate_id: str, design: Design) -> Origin:
    from ...engine import NotFound

    _need_board(design)
    build = engine.builds.get(build_id)
    layers = 1 if build.config.layers == 1 else _stack(design)
    machine = _machine_for(engine, build.config.machine, layers)
    write, key = _export(engine, design, machine), _key(design, machine)
    if candidate_id == build.best:
        try:
            write, key = _copy(engine.builds.board(build_id)), ""
        except NotFound:
            pass
    plan = engine.builds._store(build_id).load_plan()
    if layers == 2 and (plan or {}).get("layers") == 1:
        layers, machine = 1, _machine_for(engine, build.config.machine, 1)
    return Origin(design, write, None, key, layers, build=build, plan=plan, machine=machine)


def of_run(engine: Engine, run_id: str, version: str, design: Design) -> Origin:
    _need_board(design)
    run = engine.get(run_id)
    path = engine.resolve_design(run.design_path, confine=False)
    if version == "original":
        return of_file(engine, path, design, run=run)
    made = engine._store(run_id).dir / "board" / "repaired.kicad_pcb"
    if made.is_file():
        return Origin(design, _copy(made), path.parent, "", _stack(design), run=run)
    raise ValueError("the repair changed the circuit but not the layout, so there is no board yet")


async def find(engine: Engine, source: Source) -> Origin:
    import asyncio

    from ..source import load_source

    design = await load_source(engine, source)
    if source.build_id is not None:
        return await asyncio.to_thread(
            of_build, engine, source.build_id, source.candidate_id, design
        )
    if source.run_id is not None:
        return await asyncio.to_thread(of_run, engine, source.run_id, source.version, design)
    return await asyncio.to_thread(
        of_file, engine, engine.resolve_design(source.design_path), design
    )


def bring_models(board: Path, folder: Path | None, home: Path) -> None:
    """Copy the project's own 3D models beside the board, which will lie in `home`."""
    text = board.read_text(encoding="utf-8")
    root = folder.resolve() if folder else None
    names = dict.fromkeys(_MODEL.findall(text))
    for i, name in enumerate(names):
        if root is None:
            break
        path = (root / name).resolve()
        # A path in a design must not reach files outside its own folder.
        if not path.is_relative_to(root) or not path.is_file():
            continue
        if path.suffix.lower() not in (".step", ".stp", ".wrl", ".stpz", ".step.gz"):
            continue
        if path.stat().st_size > MAX_MODEL:
            continue
        copy = board.parent / "models" / f"{i}{path.suffix.lower()}"
        copy.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, copy)
        there = (home / "models" / copy.name).as_posix()
        text = text.replace(f'(model "${{KIPRJMOD}}/{name}"', f'(model "{there}"')
    board.write_text(text, encoding="utf-8")


def has_zones(design: Design) -> bool:
    return any(not z.keepout for z in design.board.zones)


def read(path: Path) -> Design:
    return load(path)
