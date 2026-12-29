from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Container
from dataclasses import dataclass, field
from pathlib import Path

from ...export import ExportError, patch_kicad_pcb, refill_zones
from ...ingest import load, run_kicad_cli
from ...models import Board, Design
from ..order.board import _with_links
from .keep import Kept, compare, new_items

MAX_BOARD = 200_000_000
SUFFIXES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")
_DRC_SECONDS = 600
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")


@dataclass(frozen=True)
class Violation:
    kind: str
    severity: str
    text: str
    items: tuple[tuple[str, str], ...]
    x: float | None = None
    y: float | None = None

    def key(self, ids: Container[str]) -> tuple:
        """KiCad makes up an id for an item that has none in the file, a new one in each run."""
        return self.kind, tuple(sorted(own if own in ids else text for own, text in self.items))


@dataclass
class Drc:
    """KiCad's own check of one board file."""

    violations: list[Violation] = field(default_factory=list)
    open: list[Violation] = field(default_factory=list)
    ids: frozenset[str] = frozenset()

    def kinds(self) -> Counter[tuple[str, str]]:
        return Counter((v.severity, v.kind) for v in self.violations)

    def new_in(self, after: Drc) -> list[Violation]:
        """What `after` reports and this check does not."""
        ids = self.ids | after.ids
        known = Counter(v.key(ids) for v in self.violations)
        found = []
        for v in after.violations:
            if known[key := v.key(ids)]:
                known[key] -= 1
            else:
                found.append(v)
        return found


def _violation(row: dict) -> Violation:
    items = [i for i in row.get("items", []) if isinstance(i, dict)]
    placed = [i for i in items if isinstance(i.get("pos"), dict)]
    # A zone is named by a corner of its border, which may be far away.
    placed.sort(key=lambda i: str(i.get("description", "")).startswith("Zone"))
    spots = [(float(i["pos"].get("x", 0)), float(i["pos"].get("y", 0))) for i in placed]
    return Violation(
        kind=str(row.get("type", "unknown")),
        severity=str(row.get("severity", "error")),
        text=str(row.get("description", "")),
        items=tuple((str(i.get("uuid", "")), str(i.get("description", ""))) for i in items),
        x=spots[0][0] if spots else None,
        y=spots[0][1] if spots else None,
    )


def drc(board: Path) -> Drc:
    """Run KiCad's design rules check on a board that stands alone, without its schematic."""
    with tempfile.TemporaryDirectory(prefix="freppy-drc-") as tmp:
        out = Path(tmp) / "drc.json"
        command = ["pcb", "drc", "--format", "json", "--severity-error", "--severity-warning"]
        run_kicad_cli([*command, "--all-track-errors"], board, out, _DRC_SECONDS)
        found = json.loads(out.read_text(encoding="utf-8"))
    return Drc(
        [_violation(v) for v in found.get("violations", [])],
        [_violation(v) for v in found.get("unconnected_items", [])],
        frozenset(_UUID.findall(read(board))),
    )


def read(board: Path) -> str:
    return board.read_bytes().decode("utf-8", errors="surrogateescape")


def bring(source: Path, folder: Path) -> Path:
    """Copy a board and its rules into an own folder, with every empty zone filled.

    Without its schematic beside it, KiCad and freppy both take the nets from the board.
    """
    if source.suffix != ".kicad_pcb":
        raise ValueError(f"{source.name} is not a KiCad board file")
    if source.stat().st_size > MAX_BOARD:
        raise ValueError(f"{source.name} is too large")
    folder.mkdir(parents=True, exist_ok=True)
    board = folder / source.name
    _rules(source, board)
    refill_zones(source, board)
    compare(read(source), read(board))
    return board


def _rules(source: Path, target: Path) -> None:
    for suffix in SUFFIXES[1:]:
        if source.with_suffix(suffix).is_file():
            shutil.copyfile(source.with_suffix(suffix), target.with_suffix(suffix))


def open_board(board: Path) -> Design:
    design = load(board)
    if design.board is None:
        raise ValueError(f"{board.name} holds no board")
    return _with_links(design)


def put(before: Design, after: Board, folder: Path) -> tuple[Path, Kept]:
    """Write `before` with the copper of `after` as a new file, and prove nothing else changed."""
    source = Path(before.source)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / source.name
    raw = folder / f"unfilled{source.suffix}"
    for path in (raw, target):
        path.unlink(missing_ok=True)
    try:
        patch_kicad_pcb(before.model_copy(update={"board": after}), raw, original=before)
        _rules(source, raw)
        refill_zones(raw, target)
        _rules(source, target)
    except ExportError as exc:
        raise ValueError(f"the copper could not be written: {exc}") from exc
    finally:
        for suffix in SUFFIXES:
            raw.with_suffix(suffix).unlink(missing_ok=True)
    return target, compare(read(source), read(target))


def added(before: Path, after: Path) -> dict[str, tuple[str, tuple]]:
    return new_items(read(before), read(after))
