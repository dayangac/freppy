from __future__ import annotations

import tempfile
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path

from pydantic import Field

from ...models import Model
from ...parts.kicad import library_dirs
from .compare import Proof, compare, not_proven
from .errors import ConvertError
from .formats import format_of, write
from .model import Component
from .prove import prove, wanted
from .service import finite
from .sources import KICAD_LICENCE, SUFFIXES, installed, open_file, read_part

AT_ONCE = 200


class Row(Model):
    """What became of one part. `status` is `refused` when nothing was written."""

    part: str
    status: str
    file: str = ""
    largest: float = 0
    reason: str = ""


class Summary(Model):
    format: str
    rows: list[Row] = Field(default_factory=list)
    licence: str = ""

    @property
    def counts(self) -> Counter[str]:
        return Counter(r.status for r in self.rows)


Loader = tuple[str, Callable[[], Component]]


def library(name: str) -> list[Loader] | None:
    """The parts of an installed library such as `Package_SO`."""
    if "/" in name or "\\" in name or not name.strip("."):
        return None
    for root in library_dirs():
        folder = root / f"{name}.pretty"
        if folder.is_dir():
            return [(p.stem, lambda p=p: installed(f"{name}:{p.stem}"))
                    for p in sorted(folder.glob("*.kicad_mod"))]  # fmt: skip
    return None


def _file(path: Path) -> list[Loader]:
    opened = open_file(path.read_bytes(), path.name)
    return [(name, lambda name=name: read_part(opened, name)) for name in opened.parts]


def _single(path: Path) -> list[Loader]:
    try:
        return _file(path)
    except (ConvertError, OSError) as e:
        text = str(e)

        def fail() -> Component:
            raise ConvertError(text)

        return [(path.name, fail)]


def loaders(source: str) -> list[Loader]:
    """Every part of a library name, a folder or a file."""
    path = Path(source).expanduser()
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix.lower() in SUFFIXES and p.is_file())
        if not files:
            raise ConvertError(f"{source} has no part files")
        return [row for f in files for row in _single(f)]
    if path.is_file():
        return _file(path)
    if (found := library(source)) is not None:
        return found
    if ":" in source:
        return [(source, lambda: installed(source))]
    raise ConvertError(f"{source[:200]!r} is no file, folder, installed library or part")


def _groups(rows: list, size: int) -> Iterator[list]:
    for at in range(0, len(rows), size):
        yield rows[at : at + size]


def _judge_kicad(made: list[tuple[Row, Component, Path]]) -> None:
    from .judge import read_footprints

    # One start of KiCad reads many files; starting it for each part takes a second every time.
    with tempfile.TemporaryDirectory(prefix="convert-") as tmp:
        folder = Path(tmp) / "all.pretty"
        folder.mkdir()
        for i, (_, _, path) in enumerate(made):
            (folder / f"p{i}.kicad_mod").write_bytes(path.read_bytes())
        try:
            found = read_footprints([(folder, f"p{i}") for i in range(len(made))], 60 + len(made))
        except ConvertError as e:
            found = [str(e)] * len(made)
    for (row, part, _), got in zip(made, found, strict=True):
        if isinstance(got, str):
            _put(row, not_proven(got))
        else:
            _put(row, compare(wanted(part, part.openings), got, "KiCad", openings=part.openings))


def _put(row: Row, proof: Proof) -> None:
    proof = finite(proof)
    row.status, row.largest, row.reason = proof.status, proof.largest, proof.reason
    if proof.status == "differs" and not row.reason:
        bad = next((p for p in proof.pads if p.problem), None)
        row.reason = f"pad {bad.number}: {bad.problem}" if bad else ""


def convert_all(
    rows: list[Loader], name: str, out: Path, *, tell: Callable[[Row], None] = lambda r: None
) -> Summary:
    """Write every part to `out` and prove it. A part that fails never stops the others."""
    found = format_of(name)
    out.mkdir(parents=True, exist_ok=True)
    summary = Summary(format=found.id)
    for group in _groups(rows, AT_ONCE):
        made: list[tuple[Row, Component, Path]] = []
        for title, load in group:
            row = Row(part=title, status="refused")
            summary.rows.append(row)
            try:
                part = load()
                output = write(part, found.id)
                target = out / output.filename
                with target.open("x", encoding="utf-8") as f:
                    f.write(output.text)
            except FileExistsError:
                row.reason = f"{target.name} already exists"
                continue
            except (ValueError, OSError) as e:
                row.reason = str(e)[:300]
                continue
            row.file = target.name
            if part.origin == "KiCad library":
                summary.licence = KICAD_LICENCE
            if found.id == "kicad":
                made.append((row, part, target))
            else:
                _put(row, prove(part, output))
        if made:
            _judge_kicad(made)
        for row in summary.rows[-len(group) :]:
            tell(row)
    return summary
