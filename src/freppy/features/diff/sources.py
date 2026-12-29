from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import tempfile
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import Field, model_validator

from ...models import Design, Finding, Location, Machine, Severity
from ..source import Source, load_source
from .compare import _Comparer, compare
from .model import Comparison, FindingChanges
from .settings import Settings, read_settings

if TYPE_CHECKING:
    from ...engine import Engine

_RANK = {Severity.info: 0, Severity.warning: 1, Severity.error: 2}
# A message without a part or net is the same one only near its old place.
CLOSE = 2.0


class Side(Source):
    """One design to compare. `revision` is a git revision of `design_path`."""

    revision: str | None = Field(None, max_length=200)

    @model_validator(mode="after")
    def _file(self) -> Side:
        if self.revision is not None and self.design_path is None:
            raise ValueError("a revision needs a design_path")
        return self

    def label(self) -> str:
        if self.design_path is not None:
            name = Path(self.design_path).name
            return f"{name} at {self.revision}" if self.revision else name
        if self.run_id is not None:
            return self.version
        return f"layout {self.candidate_id}"


@dataclass
class Loaded:
    """`path` is a file that the checks can read; without one, `machine` has the limits.

    `digest` tells the content of the files as they were when the design was read.
    """

    name: str
    design: Design
    path: Path | None = None
    settings: Settings = field(default_factory=Settings)
    notes: list[str] = field(default_factory=list)
    machine: Machine | None = None
    digest: str | None = None


def load_file(engine: Engine, path: Path, name: str) -> Loaded:
    try:
        design = engine.modules.load(path)
    except Exception as exc:
        raise ValueError(f"{name} cannot be read: {exc}") from exc
    settings, notes = read_settings(_file_of(design, path))
    notes += [f"{name}: {w}" for w in design.warnings if w.startswith("The schematic could not")]
    return Loaded(name, design, path, settings, notes, digest=files_digest(design, path))


def files_digest(design: Design, path: Path) -> str | None:
    """The content of every file that the checks read, or None if that is not known."""
    from ...ingest.kicad_files import project_files

    if (source := _file_of(design, path)) is None:
        return None
    found = hashlib.sha256()
    try:
        for file in project_files(source) if design.format == "kicad" else [source]:
            # The folder does not matter, so a copy from git finds the result of the file itself.
            name = Path(os.path.relpath(file, source.parent)).as_posix()
            content = hashlib.sha256(file.read_bytes()).hexdigest()
            found.update(f"{name}\0{content}\0".encode())
    except OSError:
        return None
    return found.hexdigest()


def _file_of(design: Design, path: Path) -> Path | None:
    source = Path(design.source) if design.format == "kicad" and design.source else path
    return source if source.is_file() else None


@contextlib.asynccontextmanager
async def opened(engine: Engine, side: Side, *, confine: bool = True) -> AsyncIterator[Loaded]:
    """A design with a readable copy of its files, which is gone afterwards."""
    with tempfile.TemporaryDirectory(prefix="freppy-diff-") as temp:
        folder = Path(temp).resolve()
        if side.design_path is None:
            design = await load_source(engine, Source(**side.model_dump(exclude={"revision"})))
            yield Loaded(side.label(), design, machine=_machine_of(engine, side, design))
        elif side.revision is None:
            path = engine.resolve_design(side.design_path, confine=confine)
            yield await asyncio.to_thread(load_file, engine, path, side.label())
        else:
            from .revisions import extract

            path = _place_in(engine, side.design_path, confine)
            copy = await asyncio.to_thread(extract, path, side.revision, folder)
            yield await asyncio.to_thread(load_file, engine, copy, side.label())


def _machine_of(engine: Engine, side: Side, design: Design) -> Machine:
    if side.build_id is not None:
        return engine.builds.machine_of(side.build_id, design)
    return engine.modules.get_machine(engine.get(side.run_id).config.machine)


def _place_in(engine: Engine, design_path: str, confine: bool) -> Path:
    """A path that may be gone today but existed at the revision."""
    path = engine.root / design_path
    if path.exists():
        return engine.resolve_design(design_path, confine=confine)
    path = path.resolve()
    inside = (
        path.is_relative_to(engine.root) and ".freppy" not in path.relative_to(engine.root).parts
    )
    if confine and not inside:
        raise ValueError("the design must lie in the folder that freppy was started in")
    return path


def free_findings(engine: Engine, side: Loaded) -> tuple[list[Finding], list[str]]:
    """KiCad's ERC and DRC and the code checks. Returns the findings and what did not run."""
    from ...engine.fills import copy_design
    from ...engine.findings import normalise

    found, missing = [], []
    try:
        if side.path is not None:
            found += normalise(engine.modules.native_checks(side.path), "native")
        elif side.design.board:
            found += _exported_drc(engine, side)
            missing.append("KiCad ERC, because this version has no schematic file")
        else:
            missing.append("KiCad ERC and DRC, because this version has no file")
    except Exception as exc:  # noqa: BLE001
        missing.append(f"KiCad ERC and DRC: {exc}")
    taken = [f.id for f in found]
    found += normalise(engine.modules.run_checks(copy_design(side.design), {}), "check", taken)
    missing += [
        f.title
        for f in found
        if f.is_gap and (f.rule == "check-failed" or f.rule.endswith("_not_run"))
    ]
    return [f for f in found if not f.is_gap], list(dict.fromkeys(missing))


def _exported_drc(engine: Engine, side: Loaded) -> list[Finding]:
    from ...engine.drc import export_and_check

    with tempfile.TemporaryDirectory(prefix="freppy-diff-") as temp:
        machine = side.machine or engine.modules.get_machine("generic-fab")
        board = Path(temp) / "drc" / "board.kicad_pcb"
        return export_and_check(engine.modules, side.design, board, machine)[0]


def _spot(loc: Location) -> tuple:
    return loc.ref, loc.pin, loc.net


def _shape(f: Finding) -> tuple:
    # Without a place, only the title tells two findings of a rule apart.
    return (
        f.rule,
        "" if f.locations else f.title,
        tuple(sorted({tuple(x or "" for x in _spot(loc)) for loc in f.locations})),
    )


def _points(f: Finding) -> list[tuple[float, float]]:
    return [(x.x, x.y) for x in f.locations if x.x is not None and x.y is not None]


def _apart(a: Finding, b: Finding) -> float:
    p, q = _points(a), _points(b)
    if not p or not q:
        return 0.0
    return min(max(abs(x[0] - y[0]), abs(x[1] - y[1])) for x in p for y in q)


def pair_findings(
    old: list[Finding], new: list[Finding], comparer: _Comparer | None = None
) -> dict[int, int]:
    """Which old finding is which new one, by position in the lists; each is used once."""
    moved = [_as_new(f, comparer) for f in old] if comparer else old
    free = dict(enumerate(new))
    pairs: dict[int, int] = {}
    ids = {f.id: j for j, f in enumerate(new)}
    for i, f in enumerate(old):
        j = ids.get(f.id)
        if j in free and new[j].rule == f.rule:
            pairs[i] = j
            del free[j]
    shapes = {j: _shape(g) for j, g in free.items()}
    rated = []
    for i, f in enumerate(moved):
        if i in pairs:
            continue
        shape, on_part = _shape(f), any(x.ref for x in f.locations)
        for j, g in free.items():
            if shapes[j] == shape and ((far := _apart(f, g)) <= CLOSE or on_part):
                rated.append((far, i, j))
    for _, i, j in sorted(rated):
        if i not in pairs and j in free:
            pairs[i] = j
            del free[j]
    return pairs


def worse(old: Finding, new: Finding) -> bool:
    return _RANK[new.severity] > _RANK[old.severity]


def compare_findings(
    old: Iterable[Finding], new: Iterable[Finding], comparer: _Comparer | None = None
) -> FindingChanges:
    """Findings that came, went and stayed. A part or net under a new name is the same one."""
    old, new = list(old), list(new)
    pairs = pair_findings(old, new, comparer)
    stayed = {j for i, j in pairs.items() if not worse(old[i], new[j])}
    return FindingChanges(
        new=[f for j, f in enumerate(new) if j not in stayed],
        gone=[f for i, f in enumerate(old) if i not in pairs],
        same=[f for j, f in enumerate(new) if j in stayed],
    )


def _as_new(f: Finding, comparer: _Comparer) -> Finding:
    dx, dy = comparer.shift
    places = [
        loc.model_copy(
            update={
                "ref": comparer.parts.get(loc.ref, loc.ref) if loc.ref else None,
                "net": comparer.net(loc.net),
                "x": loc.x + dx if loc.x is not None else None,
                "y": loc.y + dy if loc.y is not None else None,
            }
        )
        for loc in f.locations
    ]
    return f.model_copy(update={"locations": places})


async def compare_sides(
    engine: Engine, a: Loaded, b: Loaded, *, findings: bool = True
) -> tuple[Comparison, _Comparer]:
    found, comparer = await asyncio.to_thread(
        compare, a.design, b.design, a.settings, b.settings, (a.name, b.name), [*a.notes, *b.notes]
    )
    if findings:
        from .kept import kept_findings

        (old, not_a), (new, not_b) = await asyncio.gather(
            asyncio.to_thread(kept_findings, engine, a),
            asyncio.to_thread(kept_findings, engine, b),
        )
        found.findings = await asyncio.to_thread(compare_findings, old, new, comparer)
        found.findings.not_run = list(dict.fromkeys([*not_a, *not_b]))
    return found, comparer
