from __future__ import annotations

import hashlib
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from ...ingest.kicad_files import project_files
from ...models import Finding
from .sources import Loaded, _file_of, free_findings

if TYPE_CHECKING:
    from ...engine import Engine

KEEP = 16
_kept: OrderedDict[str, tuple[list[Finding], list[str]]] = OrderedDict()
_lock = Lock()


def digest_of(side: Loaded) -> str | None:
    if side.path is None:
        limits = side.machine.model_dump_json() if side.machine else ""
        return hashlib.sha256((side.design.model_dump_json() + limits).encode()).hexdigest()
    source = _file_of(side.design, side.path)
    if source is None:
        return None
    files = project_files(source) if side.design.format == "kicad" else [source]
    found = hashlib.sha256()
    for file in files:
        # The folder does not matter, so a copy from git finds the result of the file itself.
        name = Path(*file.parts[len(source.parent.parts) :]) if file.is_relative_to(
            source.parent
        ) else Path(file.name)  # fmt: skip
        content = hashlib.sha256(file.read_bytes()).hexdigest()
        found.update(f"{name.as_posix()}\0{content}\0".encode())
    return found.hexdigest()


def kept_findings(engine: Engine, side: Loaded) -> tuple[list[Finding], list[str]]:
    """The free findings, from memory if the same files were checked before."""
    try:
        key = digest_of(side)
    except OSError:
        key = None
    if key:
        with _lock:
            if known := _kept.get(key):
                _kept.move_to_end(key)
                return known
    found = free_findings(engine, side)
    # A check that did not run may work next time.
    if key and not found[1]:
        with _lock:
            _kept[key] = found
            while len(_kept) > KEEP:
                _kept.popitem(last=False)
    return found
