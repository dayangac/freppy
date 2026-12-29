from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from ...export.source import board_path

if TYPE_CHECKING:
    from .session import Session

SUFFIXES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")
CHANGED = "The board file has changed since you started"


def _content(path: Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix != ".kicad_pro":
        return raw
    # KiCad writes this file again when it only opens a project; just the limits count.
    try:
        tree = json.loads(raw)
        limits = [tree.get("board", {}).get("design_settings"), tree.get("net_settings")]
    except (ValueError, AttributeError):
        return raw
    return json.dumps(limits, sort_keys=True).encode()


def fingerprint(board: Path) -> str:
    """Changes when a KiCad board, its limits or its own rules change."""
    digest = hashlib.sha256()
    for suffix in SUFFIXES:
        path = board.with_suffix(suffix)
        try:
            content = _content(path)
        except FileNotFoundError:
            content = b""
        digest.update(f"{suffix} {len(content)}\n".encode() + content)
    return digest.hexdigest()


def keep_files(board: Path, folder: Path) -> Path:
    """Copy a board with its limits and rules, so that later work can start from this state."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for suffix in SUFFIXES:
        if board.with_suffix(suffix).is_file():
            shutil.copyfile(board.with_suffix(suffix), folder / f"{board.stem}{suffix}")
    return folder / board.name


def has_changed(session: Session) -> bool:
    """Whether the user's file is no longer the one that these edits were made on."""
    board = board_path(session.state(0).design)
    return board is not None and session.about.get("files") != fingerprint(board)


def kept_board(session: Session) -> Path | None:
    """The copy of the user's file from the start of the session."""
    board = board_path(session.state(0).design)
    if board is None or session.folder is None:
        return None
    path = session.folder / "origin" / board.name
    return path if path.is_file() else None
