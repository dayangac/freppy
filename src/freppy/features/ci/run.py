from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ... import __version__
from ...models import Finding, Severity
from ..diff.compare import compare
from ..diff.kept import kept_findings
from ..diff.revisions import GitError, exists_at, top_of
from ..diff.sources import Side, _file_of, opened, pair_findings, worse
from ..diff.words import change_line
from .lost import MAIN, Lost, find_lost, leads_out, stem_of
from .model import Accepted, Baseline, Checked, Item, Report
from .rules import Loose, loosened

if TYPE_CHECKING:
    from ...engine import Engine
    from ..diff.sources import Loaded

MOST_CHANGES = 40
MAX_DESIGNS = 200


class NoDesign(ValueError):
    pass


def root_of(paths: list[Path]) -> Path:
    """The repository of the first path, or else the current folder."""
    first = paths[0].absolute()
    try:
        # A named folder that became a link must not choose another repository.
        return top_of(first if first.is_dir() and not first.is_symlink() else first.parent)
    except GitError:
        return Path.cwd()


def designs(engine: Engine, paths: list[Path]) -> list[Path]:
    """Each named design, and those below each named folder."""
    found: dict[Path, None] = {}
    for path in paths:
        if not path.exists():
            raise ValueError(f"{path} does not exist")
        if path.is_file():
            found[path.absolute()] = None
            continue
        top = path.resolve()
        for item in engine.modules.find_designs(path):
            design = Path(item["path"]).absolute()
            # A link in a pull request could point anywhere on the machine that runs this.
            if design.resolve().is_relative_to(top):
                found[design] = None
    if not found:
        raise NoDesign(f"no design in {', '.join(map(str, paths))}")
    if len(found) > MAX_DESIGNS:
        raise ValueError(f"more than {MAX_DESIGNS} designs; name fewer folders")
    return list(found)


def _shown(path: Path, root: Path) -> str:
    for base, place in ((root, path), (root.resolve(), path.resolve())):
        if place.is_relative_to(base):
            return place.relative_to(base).as_posix()
    return path.name


_REF = re.compile(r'\((?:property "Reference"|reference) "((?:[^"\\]|\\.)*)"')


class _Lines:
    """Where a part stands in the files of a design, so that a report can point at it."""

    def __init__(self, side: Loaded, path: Path, root: Path) -> None:
        source = _file_of(side.design, path) or path
        self.files: dict[str, str] = {}
        self.at: dict[tuple[str, str], tuple[str, int]] = {}
        self.main = _shown(source, root)
        for suffix, files in self._files(source).items():
            for file in files:
                shown = _shown(file, root)
                self.files.setdefault(suffix, shown)
                text = file.read_text(encoding="utf-8", errors="replace")
                for n, line in enumerate(text.splitlines(), 1):
                    if '"' in line and (found := _REF.search(line)):
                        self.at.setdefault((suffix, found[1]), (shown, n))

    @staticmethod
    def _files(source: Path) -> dict[str, list[Path]]:
        from ...ingest.kicad_files import project_files

        if source.suffix == ".json":
            return {}
        found: dict[str, list[Path]] = {".kicad_sch": [], ".kicad_pcb": []}
        for file in project_files(source):
            if file.suffix in found:
                found[file.suffix].append(file)
        found[".kicad_sch"].sort(key=lambda p: p.stem != source.stem)
        return found

    def of(self, f: Finding) -> tuple[str, int]:
        board = f.rule.startswith(("drc_", "parity_"))
        order = [".kicad_pcb", ".kicad_sch"] if board else [".kicad_sch", ".kicad_pcb"]
        for suffix in order:
            for loc in f.locations:
                if loc.ref and (place := self.at.get((suffix, loc.ref))):
                    return place
        return next((self.files[s] for s in order if s in self.files), self.main), 1


async def check(
    engine: Engine, paths: list[Path], *, base: str | None = None,
    baseline: Baseline | None = None, fail_on: Severity = Severity.error,
) -> Report:  # fmt: skip
    root = root_of(paths)
    report = Report(version=__version__, base=base, fail_on=fail_on)
    entries = (baseline or Baseline()).accepted
    lost, none = Lost(), None
    try:
        found_now = await asyncio.to_thread(designs, engine, paths)
    except NoDesign as exc:
        found_now, none = [], exc
    if base:
        for top in dict.fromkeys(root_of([p]) for p in paths):
            inside = [p for p in paths if root_of([p]) == top]
            more = await asyncio.to_thread(find_lost, engine, top, inside, found_now, base)
            lost.hidden |= more.hidden
            lost.deleted += more.deleted
    if none and not lost.hidden and not lost.deleted:
        raise none
    report.deleted = lost.deleted
    report.notes += [
        f"{name} was deleted or renamed after {base}, so it is not checked" for name in lost.deleted
    ]
    hidden = {stem_of(name) for name in lost.hidden}
    report.designs += [Checked(design=n, problems=[why]) for n, why in lost.hidden.items()]
    for path in found_now:
        name = _shown(path, root)
        if stem_of(name) in hidden:
            continue
        if link := leads_out(path, root):
            why = f"{link} is a link that leads out of the repository"
            report.designs.append(Checked(design=name, problems=[why]))
            continue
        mine = [e for e in entries if e.design == name]
        started = time.monotonic()
        found = Checked(design=name)
        try:
            await _check_one(engine, path, root, base, mine, found)
        except (ValueError, OSError, RuntimeError) as exc:
            found.problems.append(str(exc))
        found.seconds = round(time.monotonic() - started, 2)
        report.designs.append(found)
    return report


async def _check_one(
    engine: Engine, path: Path, root: Path, base: str | None, entries: list[Accepted], out: Checked
) -> None:
    async with opened(engine, Side(design_path=str(path)), confine=False) as now:
        findings, missing = await asyncio.to_thread(kept_findings, engine, now)
        out.problems += missing
        lines = await asyncio.to_thread(_Lines, now, path, root)
        out.items = [
            Item(finding=f, file=file, line=line) for f in findings for file, line in [lines.of(f)]
        ]
        if base:
            found = await _compare_base(engine, path, base, now, findings, out)
            source = PurePosixPath(lines.main)
            out.items += [
                Item(finding=x.finding(), file=str(source.with_suffix(x.suffix))) for x in found
            ]
            findings = [i.finding for i in out.items]
    accepted = [e.finding() for e in entries]
    pairs = pair_findings(accepted, findings)
    for i, j in pairs.items():
        if not worse(accepted[i], findings[j]):
            out.items[j].state, out.items[j].reason = "accepted", entries[i].reason
    out.unused = [e for i, e in enumerate(entries) if i not in pairs]


async def _compare_base(
    engine: Engine, path: Path, base: str, now: Loaded, findings: list[Finding], out: Checked
) -> list[Loose]:
    if path.suffix in MAIN and not exists_at(path, base):
        # A project file that was added beside a board does not make the board a new design.
        files = (path.with_suffix(s) for s in MAIN)
        path = next((p for p in files if exists_at(p, base)), path)
    try:
        async with opened(engine, Side(design_path=str(path), revision=base), confine=False) as was:
            before, missing = await asyncio.to_thread(kept_findings, engine, was)
            found, comparer = await asyncio.to_thread(
                compare, was.design, now.design, was.settings, now.settings
            )
    except GitError as exc:
        if "does not exist" not in str(exc):
            raise
        out.notes.append(f"new design: it does not exist at {base}")
        return []
    except ValueError as exc:
        out.notes.append(
            f"every finding counts as new, because the version at {base} is broken: {exc}"
        )
        return []
    out.notes += [f"at {base} these checks did not run: {m}" for m in missing]
    out.changes = [change_line(c)[:300] for c in found.changes[:MOST_CHANGES]]
    pairs = pair_findings(before, findings, comparer)
    for i, j in pairs.items():
        if not worse(before[i], findings[j]):
            out.items[j].state = "known"
    out.gone = [f for i, f in enumerate(before) if i not in pairs]
    out.problems += now.notes
    return loosened(was.settings, now.settings)
