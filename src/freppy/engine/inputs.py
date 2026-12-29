from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ..models import Design

SKIP_DIRS = {"node_modules", "dist", "build", "__pycache__"}
KICAD = {".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_sym"}
CODE = {".tsx", ".ts", ".json"}
MAX_FILES = 5000


def walk(root: Path, suffixes: set[str]):
    """Files under root by suffix, skipping hidden folders and never following linked ones."""
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if Path(name).suffix in suffixes and not name.startswith("."):
                yield Path(folder) / name


def design_files(path: Path) -> list[Path]:
    if path.is_dir():
        return list(walk(path, KICAD | CODE))[:MAX_FILES]
    if path.suffix in KICAD:
        found = list(walk(path.parent, KICAD))[:MAX_FILES]
        return found if path in found else [path, *found]
    if path.suffix in {".tsx", ".ts"}:
        return [path, *(p for p in sorted(path.parent.glob("*")) if p.suffix in CODE and p != path)]
    return [path]


def hash_files(files: list[Path]) -> str:
    h = hashlib.sha256()
    for file in files:
        h.update(str(file).encode() + b"\0")
        try:
            with file.open("rb") as f:
                h.update(hashlib.file_digest(f, "sha256").digest())
        except OSError:
            h.update(b"unreadable")
    return h.hexdigest()


def datasheet_files(design: Design, path: Path) -> list[Path]:
    base = path if path.is_dir() else path.parent
    found = {p for p in (base / "datasheets").glob("*") if p.is_file()}
    for part in design.parts:
        if part.datasheet and "://" not in part.datasheet:
            try:
                local = base / part.datasheet
                if local.is_file():
                    found.add(local)
            except (OSError, ValueError):
                continue
    return sorted(found)
