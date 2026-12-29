from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from ...ingest.kicad_files import project_files

_MAIN = (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru")
_STRING = re.compile(rb'"(?:[^"\\]|\\.)*+"', re.DOTALL)
MAX_FILE = 200_000_000

Stamp = dict[Path, tuple[int, int, int] | None]


def watched_files(source: Path) -> list[Path]:
    """The files of a design, and the main ones that may still appear. Lock files are not among them."""
    if source.suffix not in _MAIN:
        return [source]
    found = project_files(source) if source.exists() else [source]
    return sorted({*found, *(source.with_suffix(s) for s in _MAIN)})


def stamp(files: list[Path]) -> Stamp:
    """What tells one state of the files from another, without opening them."""
    found: Stamp = {}
    for path in files:
        try:
            info = os.stat(path)
            found[path] = info.st_mtime_ns, info.st_size, info.st_ino
        except OSError:
            found[path] = None
    return found


def last_saved(state: Stamp) -> float:
    return max((s[0] for s in state.values() if s), default=0) / 1e9


def incomplete(path: Path) -> str | None:
    """Why a file looks half written, or None."""
    if path.stat().st_size > MAX_FILE:
        return f"{path.name} is too large"
    content = path.read_bytes()
    if path.suffix in (".kicad_pro", ".json"):
        try:
            json.loads(content)
        except ValueError:
            return f"{path.name} is not complete"
    elif path.suffix in (".kicad_sch", ".kicad_pcb"):
        bare = _STRING.sub(b"", content)
        if not bare.strip() or bare.count(b"(") != bare.count(b")"):
            return f"{path.name} is not complete"
    return None


def copy_to(source: Path, folder: Path) -> tuple[Path, Stamp, str | None]:
    """Copy the files of a design.

    Returns the copied source, the state of the files, and why the copy cannot be used yet.
    """
    files = [p for p in watched_files(source) if p.is_file()]
    if source not in files:
        return source, {}, f"{source.name} is not there"
    root = Path(os.path.commonpath([p.parent for p in files]))
    before = stamp(files)
    for path in files:
        if (before[path] or (0, 0, 0))[1] > MAX_FILE:
            return source, before, f"{path.name} is too large"
        target = folder / path.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(path, target)
        except FileNotFoundError:
            return source, before, f"{path.name} is being saved"
    if stamp(files) != before:
        return source, before, "the files are being saved"
    made = folder / source.relative_to(root)
    for path in files:
        if why := incomplete(folder / path.relative_to(root)):
            return made, before, why
    return made, before, None
