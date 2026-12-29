from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..ingest.kicad_files import locate
from ..models import Design
from .sexpr import ExportError, node, parse

# Same syntax as the version written here; other files need a rewrite only KiCad can do.
OLDEST, NEWEST = 20240108, 20241229


def version(tree: list) -> int:
    found = node(tree, "version")
    return int(found[1]) if found and str(found[1]).isdigit() else 0


def read(path: Path) -> list | None:
    try:
        tree = parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ExportError):
        return None
    return tree if OLDEST <= version(tree) <= NEWEST else None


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
def _cached(path: Path, stamp: tuple[int, int]) -> list | None:
    return read(path)


def board_tree(design: Design) -> list | None:
    """The source board's contents, shared between callers: copy before changing."""
    path = board_path(design)
    if path is None or not path.is_file():
        return None
    info = path.stat()
    return _cached(path, (info.st_mtime_ns, info.st_size))
