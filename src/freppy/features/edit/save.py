from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...engine.drc import export, export_and_check
from ...engine.fills import without_fills
from ...engine.layout import NotCarried, _with_fills
from ...export.sexpr import ExportError
from ...export.source import board_path
from ...models import Candidate, Design, Finding, Severity
from .clean import rated
from .origin import CHANGED, has_changed, kept_board
from .perform import Refused
from .session import Session

if TYPE_CHECKING:
    from ...engine import Engine

NO_HOOK = "Saving an edited layout as a version is not available in this copy of freppy"


def save_build(engine: Engine, session: Session, build_id: str, candidate_id: str) -> str:
    """The id of a new child build that holds this board. KiCad judges it like any other."""
    adopt = getattr(engine.builds, "adopt", None)
    if adopt is None:
        raise Refused(NO_HOOK)
    verdict = session.verdict
    if not verdict.finished:
        raise Refused(_unfinished(session))
    if session.state().design is session.state(0).design:
        raise Refused("Nothing was changed yet")
    points, metrics = rated(session.state(), session.ctx)
    name = session.ctx.idea.name if session.ctx.idea else "layout"
    made = Candidate(
        id="edited", parent=candidate_id, design=session.state().design, legal=True, score=points,
        metrics=metrics, findings=verdict.findings, step="done", note=f"{name}, edited by hand",
    )  # fmt: skip
    return adopt(build_id, made).id


def _unfinished(session: Session) -> str:
    v = session.verdict
    said = [f"{len(v.missing)} open"] if v.missing else []
    if v.stale:
        said.append("copper areas are not filled again yet")
    other = [f for f in v.errors if f.rule != "edit.open"]
    if other:
        said.append(f"{len(other)} rules broken, first: {other[0].title}")
    return f"This board is not finished: {'; '.join(said)}"


def kicad_fill(engine: Engine, session: Session) -> Callable[[Design], tuple[Design, list[Finding]]]:
    """Fills the copper areas in a file that is thrown away, and tells what KiCad's DRC finds new."""
    project = _origin(session)

    def fill(design: Design) -> tuple[Design, list[Finding]]:
        with tempfile.TemporaryDirectory(prefix="freppy-edit-") as folder:
            path = Path(folder) / "fill" / "board.kicad_pcb"
            try:
                found, _ = export_and_check(
                    engine.modules, without_fills(design), path, session.ctx.machine, project
                )
                errors = [f for f in _errors(found) if _key(f) not in _before(engine, session)]
                return _with_fills(design, engine.modules.load(path)), errors
            except (ExportError, NotCarried) as exc:
                raise Refused(f"KiCad could not fill the areas: {exc}") from None

    return fill


def losses(engine: Engine, session: Session) -> dict[str, Any]:
    """How a copy of the user's board would be written, and what it would lose. Writes nothing."""
    with tempfile.TemporaryDirectory(prefix="freppy-edit-") as folder:
        way, notes = _write(engine, session, Path(folder) / "try" / "board.kicad_pcb")
    return {"way": way, "notes": notes}


def _write(engine: Engine, session: Session, path: Path, check: bool = False):
    """Patch the user's file if that is possible, else write a new one. Returns how, and notes."""
    base, design = session.state(0).design, session.state().design
    project, kept = _origin(session), kept_board(session)
    if project == kept:
        base, design = (d.model_copy(update={"source": str(kept)}) for d in (base, design))
    run = export_and_check if check else export
    moved = _placed(base) != _placed(design) or base.board.outline != design.board.outline
    # An older board without its own copy cannot be patched, because the file is another one now.
    if not moved and (project == kept or not has_changed(session)):
        try:
            done = run(engine.modules, design, path, session.ctx.machine, project, base)
            return ("patched", *done) if check else ("patched", done)
        except ExportError:
            pass
    try:
        done = run(engine.modules, design, path, session.ctx.machine, project)
    except ExportError as exc:
        raise Refused(f"KiCad's file cannot be written: {exc}") from None
    return ("new", *done) if check else ("new", done)


def _origin(session: Session) -> Path | None:
    """The user's file, or the copy from the start if the file has changed since."""
    kept = kept_board(session)
    return kept if kept and has_changed(session) else board_path(session.state(0).design)


def _placed(design: Design) -> dict:
    return {p.ref: p.placement for p in design.parts}


def save_copy(engine: Engine, session: Session, *, keep: bool = False) -> dict[str, Any]:
    """Write the board beside the user's own, in a new folder. The original is only read."""
    base = session.state(0).design
    source = board_path(base)
    older = has_changed(session)
    if older and not keep:
        raise Refused(f"{CHANGED}. Start again from the file, or keep your edits as a copy")
    if source is None or not (source.is_file() or kept_board(session)):
        raise Refused("The board file of this design is gone")
    home, stem = source.parent, source.stem
    root = engine.root.resolve()
    if not home.is_dir() or not home.resolve().is_relative_to(root) or ".freppy" in home.resolve().relative_to(root).parts:
        home = root
    if session.state().design is base:
        raise Refused("Nothing was changed yet")
    before = _before(engine, session)
    with tempfile.TemporaryDirectory(prefix="freppy-edit-") as folder:
        made = Path(folder) / "made" / f"{stem}-edited.kicad_pcb"
        way, findings, notes = _write(engine, session, made, check=True)
        errors = _errors(findings)
        if not older and has_changed(session):
            raise Refused(f"{CHANGED}. Nothing was saved")
        target = _free_folder(home, f"{stem}-edited")
        shutil.copytree(made.parent, target, dirs_exist_ok=True)
    fresh = [f for f in errors if _key(f) not in before]
    return {
        "path": str((target / made.name).relative_to(root)), "way": way, "notes": notes,
        "kicad_errors": len(errors), "kicad_new": [f.title for f in fresh[:20]],
        "finished": session.verdict.finished and not fresh,
    }  # fmt: skip


def _before(engine: Engine, session: Session) -> set[tuple]:
    """What KiCad's DRC already finds on the user's own file."""
    if session.before is None:
        source = _origin(session)
        found = engine.modules.native_checks(source) if source and source.is_file() else []
        session.before = {_key(f) for f in _errors(found)}
    return session.before


def _errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == Severity.error or f.is_gap]


def _key(f: Finding) -> tuple:
    return f.rule, tuple(sorted({(s.ref or "", s.pin or "", s.net or "") for s in f.locations}))


def _free_folder(home: Path, name: str) -> Path:
    """A folder that did not exist; nothing is ever written over."""
    for n in range(1, 1000):
        folder = home / (name if n == 1 else f"{name}-{n}")
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise Refused("There are too many copies of this board already")
