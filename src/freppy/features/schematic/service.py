from __future__ import annotations

import hashlib
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from ...ingest import IngestError
from ...ingest.kicad_files import locate, project_files
from ...models import Design
from ..source import Source, load_source
from .judge import write_files
from .measure import MEANING, measure
from .project import Project, make_project
from .sheet import Schematic, draw
from .sheets import Sheet, read_sheets

if TYPE_CHECKING:
    from ...engine import Engine

KEPT = 12


class SheetName(BaseModel):
    title: str
    refs: list[str]
    nets: list[str]


class View(BaseModel):
    """`own` sheets come from the user's files; the others are drawn by freppy from the netlist."""

    drawn_by: Literal["own", "freppy"]
    name: str
    sheets: list[SheetName]
    notes: list[str] = []
    files: bool = False


class Proof(BaseModel):
    """What KiCad says about the drawing and about the project it belongs to."""

    ok: bool
    pins: int
    problems: list[str]
    circuit: list[str]
    board: bool
    numbers: list[dict[str, Any]] = []
    meaning: dict[str, str] = MEANING


@dataclass
class Origin:
    design: Design
    key: str
    titles: dict[str, str] = field(default_factory=dict)
    # The user's root sheet, when there is one that shows this design.
    own: Path | None = None
    # Writes the board and its rules to a path.
    board: Callable[[Path], None] | None = None
    notes: list[str] = field(default_factory=list)


def roles(plan: dict | None) -> dict[str, str]:
    """What each part is for, as the plan of a build says."""
    parts = ((plan or {}).get("plan") or {}).get("parts") or []
    return {
        str(p["ref"]): str(p["role"])
        for p in parts if isinstance(p, dict) and p.get("ref") and p.get("role")
    }  # fmt: skip


def _own_sheet(engine: Engine, source: Source, path: Path) -> Path | None:
    project = locate(path)
    if project is None or project.schematic is None:
        return None
    if source.run_id is None or source.version == "original":
        return project.schematic
    folder = engine._store(source.run_id).dir / "schematic"
    # Only a repair that could be written into the sheets has its own copy.
    return next(iter(sorted(folder.rglob(project.schematic.name))), None)


def _digest(*texts: str | bytes) -> str:
    made = hashlib.sha256()
    for text in texts:
        data = text.encode() if isinstance(text, str) else text
        made.update(len(data).to_bytes(8, "big") + data)
    return made.hexdigest()


async def find(engine: Engine, source: Source) -> Origin:
    import asyncio

    design = await load_source(engine, source)
    return await asyncio.to_thread(_find, engine, source, design)


def _find(engine: Engine, source: Source, design: Design) -> Origin:
    text = design.model_dump_json(exclude={"board"})
    if source.build_id is not None:
        plan = engine.builds._store(source.build_id).load_plan()
        titles = roles(plan)
        key = _digest(
            text, source.build_id, source.candidate_id or "", repr(sorted(titles.items()))
        )
        return Origin(design, key, titles, board=_board_of(engine, source, design))
    path = (
        engine.resolve_design(engine.get(source.run_id).design_path, confine=False)
        if source.run_id else engine.resolve_design(source.design_path)
    )  # fmt: skip
    own = _own_sheet(engine, source, path) if design.format == "kicad" else None
    if own:
        files = [p.read_bytes() for p in project_files(own) if p.suffix == ".kicad_sch"]
        return Origin(design, _digest(text, str(own), *files), own=own)
    notes = []
    if source.version == "repaired":
        notes.append("The repair is not in your own sheets, so freppy drew this one.")
    # A board changes without its netlist, and the zip holds the board.
    whole = design.board.model_dump_json() if design.board else ""
    board = _board_of(engine, source, design)
    return Origin(design, _digest(text, whole, str(path)), board=board, notes=notes)


def _board_of(engine: Engine, source: Source, design: Design) -> Callable[[Path], None] | None:
    if design.board is None:
        return None
    from ..order.board import of_build, of_file, of_run

    def write(target: Path) -> None:
        if source.build_id is not None:
            made = of_build(engine, source.build_id, source.candidate_id, design)
        elif source.run_id is not None:
            made = of_run(engine, source.run_id, source.version, design)
        else:
            made = of_file(engine, engine.resolve_design(source.design_path), design)
        made.write(target)

    return write


@dataclass
class _Work:
    lock: threading.Lock = field(default_factory=threading.Lock)
    schematic: Schematic | None = None
    sheets: list[Sheet] | None = None
    proof: Proof | None = None
    project: Project | None = None


class Desk:
    """Keeps the last drawings, because KiCad needs seconds for each."""

    def __init__(self) -> None:
        self._works: OrderedDict[str, _Work] = OrderedDict()
        self._lock = threading.Lock()

    def _work(self, key: str) -> _Work:
        with self._lock:
            work = self._works.setdefault(key, _Work())
            self._works.move_to_end(key)
            while len(self._works) > KEPT:
                self._works.popitem(last=False)
            return work

    def _drawn(self, work: _Work, origin: Origin) -> Schematic:
        if work.schematic is None:
            if not origin.design.parts:
                raise ValueError("this design has no parts to draw")
            work.schematic = draw(origin.design, titles=origin.titles)
        return work.schematic

    def sheets(self, origin: Origin) -> list[Sheet]:
        work = self._work(origin.key)
        with work.lock:
            if work.sheets is None:
                if origin.own:
                    work.sheets = read_sheets(origin.own, origin.design)
                else:
                    schematic = self._drawn(work, origin)
                    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
                        root = write_files(schematic, Path(temp) / "sheets")
                        work.sheets = read_sheets(root, origin.design)
                if not work.sheets:
                    raise IngestError("KiCad drew no sheet of this design")
            return work.sheets

    def view(self, origin: Origin) -> View:
        sheets = self.sheets(origin)
        return View(
            drawn_by="own" if origin.own else "freppy",
            name=origin.design.name,
            sheets=[
                SheetName(
                    title=s.use.title,
                    refs=sorted({x.ref for x in s.symbols}),
                    nets=sorted({x.net for x in s.marks}),
                )
                for s in sheets
            ],
            notes=origin.notes + _left_out(sheets),
            files=origin.own is None,
        )

    def sheet(self, origin: Origin, index: int) -> dict[str, Any]:
        sheets = self.sheets(origin)
        if not 0 <= index < len(sheets):
            raise ValueError("there is no such sheet")
        made = sheets[index]
        return {
            "width": made.picture.width,
            "height": made.picture.height,
            "bounds": made.picture.bounds,
            "shapes": [asdict(s) for s in made.picture.shapes],
            "symbols": [asdict(s) for s in made.symbols],
            "pins": [{"ref": r, "number": n, "at": at} for r, n, at in made.pins],
            "marks": [asdict(m) for m in made.marks],
        }

    def project(self, origin: Origin) -> Project:
        """The whole KiCad project. Raises ValueError for a design with its own sheets."""
        if origin.own:
            raise ValueError("this design has its own KiCad sheets already")
        work = self._work(origin.key)
        with work.lock:
            if work.project is None:
                schematic = self._drawn(work, origin)
                with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
                    board = None
                    if origin.board:
                        board = Path(temp) / "board.kicad_pcb"
                        origin.board(board)
                    work.project = make_project(
                        origin.design, board, titles=origin.titles, schematic=schematic
                    )
            return work.project

    def proof(self, origin: Origin) -> Proof:
        made = self.project(origin)
        work = self._work(origin.key)
        with work.lock:
            if work.proof is None:
                verdict = made.verdict
                work.proof = Proof(
                    ok=made.ok, pins=verdict.pins, circuit=verdict.circuit, board=made.board,
                    problems=verdict.problems + made.parity + made.changed,
                    numbers=numbers(made.schematic),
                )  # fmt: skip
            return work.proof


def numbers(schematic: Schematic) -> list[dict[str, Any]]:
    """The readability numbers of each sheet that shows parts."""
    files = list(schematic.files.items())
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        found = []
        for name, text in files[1:] or files:
            path = Path(temp) / name
            path.write_text(text, encoding="utf-8")
            found.append(measure(path).as_dict())
    return found


def _left_out(sheets: list[Sheet]) -> list[str]:
    count = sum(s.picture.left_out for s in sheets)
    if not count:
        return []
    return [f"{count} {'picture is' if count == 1 else 'pictures are'} not shown."]


_desks: dict[Path, Desk] = {}


def desk_for(root: Path) -> Desk:
    """The page and the chat share the drawings of one workspace."""
    return _desks.setdefault(root, Desk())
