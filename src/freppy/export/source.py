from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..ingest.errors import IngestError
from ..ingest.kicad_cli import saved_for_kicad_9
from ..ingest.kicad_files import locate
from ..ingest.sexpr import unpacked
from ..models import Design
from .sexpr import ExportError, node, parse

# Same syntax as the version written here; other files need a rewrite only KiCad can do.
OLDEST, NEWEST = 20240108, 20241229
# Footprints of KiCad 10 and 11 differ only in the entries below.
_NEWEST_LIBRARY = 20261031
_NEW_ENTRIES = {"duplicate_pad_numbers_are_jumpers", "point"}


def version(tree: list) -> int:
    found = node(tree, "version")
    return int(found[1]) if found and str(found[1]).isdigit() else 0


def _parsed(path: Path) -> list | None:
    try:
        return parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ExportError):
        return None


def read_footprint(path: Path) -> list | None:
    """A library footprint, without what only newer versions of KiCad know."""
    tree = _parsed(path)
    if tree is None or not OLDEST <= version(tree) <= _NEWEST_LIBRARY:
        return None
    try:
        tree = unpacked(tree)
    except IngestError:
        return None
    tree[:] = [x for x in tree if not (isinstance(x, list) and x and x[0] in _NEW_ENTRIES)]
    return tree


def board_path(design: Design) -> Path | None:
    """The KiCad board a design was loaded from, or None if it did not come from one."""
    source = Path(design.source)
    if design.format != "kicad" or not source.is_absolute():
        return None
    if source.is_file() or source.is_dir():
        project = locate(source)
        return project.board if project else None
    return source.with_suffix(".kicad_pcb") if source.suffix.startswith(".kicad_") else source


@lru_cache(maxsize=4)
def _cached(path: Path, stamp: tuple[int, int]) -> tuple[list | None, list[str]]:
    tree = _parsed(path)
    if tree is None or version(tree) < OLDEST:
        return None, []
    if version(tree) <= NEWEST:
        return tree, []
    if (older := saved_for_kicad_9(path)) is None:
        return None, []
    return parse(older[0]), older[1]


def _board(design: Design) -> tuple[list | None, list[str]]:
    path = board_path(design)
    if path is None or not path.is_file():
        return None, []
    info = path.stat()
    return _cached(path, (info.st_mtime_ns, info.st_size))


def board_tree(design: Design) -> list | None:
    """The source board's contents, shared between callers: copy before changing."""
    return _board(design)[0]


def left_out(design: Design) -> list[str]:
    """What a board from a newer KiCad lost on its way into `board_tree`."""
    return _board(design)[1]
