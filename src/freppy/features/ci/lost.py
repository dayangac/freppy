from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from ...ingest.discover import is_circuit_json
from ...ingest.kicad_files import is_skipped_dir, project_files
from ..diff.revisions import blob, commit_of, files_at, files_now

if TYPE_CHECKING:
    from ...engine import Engine

MAIN = (".kicad_pro", ".kicad_sch", ".kicad_pcb")
_ALL = (*MAIN, ".kicad_dru")
MAX_SHEETS = 3000


@dataclass
class Lost:
    """Designs of the base revision that this check does not see, by path in the repository."""

    hidden: dict[str, str] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)


def stem_of(name: str) -> str:
    """What the files of one design have in common."""
    path = PurePosixPath(name)
    return str(path.with_suffix("")) if path.suffix in _ALL else name


def real(path: Path) -> Path:
    """The absolute path, with links resolved in its folder but not in the last part."""
    path = Path(os.path.abspath(path))
    return path.parent.resolve() / path.name


def leads_out(design: Path, top: Path) -> str | None:
    """The first file of a design, or folder above it, that is a link out of the repository."""
    top = top.resolve()
    files = [design] if design.suffix == ".json" else [design.with_suffix(s) for s in _ALL]
    for path in [*files, *design.parents]:
        inside = path.is_symlink() and path.parent.resolve().is_relative_to(top)
        if inside and not path.resolve().is_relative_to(top):
            return path.name
    return None


def _is_design(name: str) -> bool:
    return PurePosixPath(name).suffix in MAIN or is_circuit_json(Path(name))


def _below(name: str, folder: str) -> bool:
    return folder == "." or name.startswith(f"{folder}/")


def _designs_at(engine: Engine, top: Path, commit: str, place: str, was: dict) -> list[str]:
    """The designs below a folder as `find_designs` saw them at a commit."""
    names = []
    for name in was:
        inside = PurePosixPath(name).relative_to(place) if _below(name, place) else None
        if inside and _is_design(name) and not any(map(is_skipped_dir, inside.parts[:-1])):
            names.append(name)
    if sum(n.endswith(".kicad_sch") for n in names) > MAX_SHEETS:
        raise ValueError(f"more than {MAX_SHEETS} sheets at the base; name fewer folders")
    with tempfile.TemporaryDirectory(prefix="freppy-ci-") as temp:
        root = Path(temp).resolve()
        for name in names:
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            # Only a schematic has to be read to know whether it is a design of its own.
            sheet = name.endswith(".kicad_sch")
            file.write_bytes(blob(top, f"{commit}:{name}") if sheet else b"")
        found = engine.modules.find_designs(root / place)
        return [Path(f["path"]).relative_to(root).as_posix() for f in found]


def _link_in(top: Path, name: str) -> str | None:
    path = PurePosixPath(name)
    for part in reversed([path, *path.parents][:-1]):
        if (top / part).is_symlink():
            return str(part)
    return None


def find_lost(engine: Engine, top: Path, paths: list[Path], checked: list[Path], base: str) -> Lost:
    """Compare the designs of the base revision with those that are checked now."""
    top, out = top.resolve(), Lost()
    commit = commit_of(top, base)
    was, now = files_at(top, commit), files_now(top)
    seen = {stem_of(str(real(d))) for d in checked}
    used = {
        f.resolve() for d in checked for f in ([d] if d.suffix == ".json" else project_files(d))
    }
    fresh = [
        n for n, content in now.items()
        if _is_design(n) and was.get(n) != content and os.path.lexists(top / n)
        and (top / n).resolve() not in used
    ]  # fmt: skip
    for path in map(real, paths):
        if not path.is_relative_to(top):
            raise ValueError(f"{path.name} is not in the repository {top.name}")
        place = path.relative_to(top).as_posix()
        if place in was:
            found = [place]
        else:
            found = _designs_at(engine, top, commit, place, was)
        for name in found:
            _judge(top, name, place, was, now, seen, used, fresh, out)
    out.deleted = list(dict.fromkeys(out.deleted))
    return out


def _judge(
    top: Path, name: str, place: str, was: dict[str, str], now: dict[str, str], seen: set[str],
    used: set[Path], fresh: list[str], out: Lost,
) -> None:  # fmt: skip
    stem = stem_of(name)
    files = [f for f in (stem + s for s in _ALL) if f in was] or [name]
    if link := next(filter(None, (_link_in(top, f) for f in files)), None):
        out.hidden[name] = f"{link} is now a link, and freppy does not follow it"
        return
    files = [f for f in files if not f.endswith(".kicad_dru")]
    left = [f for f in files if (top / f).is_file()]
    checked = str(top / stem) in seen
    if left and not checked:
        if any((top / f).resolve() not in used for f in left):
            out.hidden[name] = "it is still there, but not found as a design any more"
        return
    gone = [f for f in files if f not in left]
    if not gone:
        return
    names, kinds = {PurePosixPath(f).name for f in gone}, {PurePosixPath(f).suffix for f in gone}
    contents = {was[f] for f in gone}
    for other in fresh:
        path = PurePosixPath(other)
        # Anything new and unseen in a named folder may be the design under another name.
        near = _below(other, place) and path.suffix in kinds
        if near or path.name in names or now[other] in contents:
            what = " and ".join(sorted(names)) if checked else "it"
            out.hidden[name] = f"{what} is gone, and {other} is new but not checked"
            return
    out.deleted += gone if checked else [name]
