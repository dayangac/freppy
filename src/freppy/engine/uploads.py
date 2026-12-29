from __future__ import annotations

import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from .tables import TABLES, clean_table, is_table

MAX_FILES = 64
# Projects with their own footprint libraries bring one file for each footprint.
MAX_FORM_FILES = 1000
MAX_DEPTH = 8
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
# TypeScript designs are code, so they are never accepted from a request.
SUFFIXES = (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_sym", ".kicad_mod",
            ".circuit.json")  # fmt: skip
NAME = re.compile(r"\w[\w .,=~+()-]{0,119}")


def check_names(names: list[str]) -> None:
    if not names:
        raise ValueError("no files were sent")
    if len(names) > MAX_FORM_FILES:
        raise ValueError(f"more than {MAX_FORM_FILES} files")
    if sum(not n.endswith(".kicad_mod") for n in names) > MAX_FILES:
        raise ValueError(f"more than {MAX_FILES} files that are not footprints")
    seen = set()
    for name in names:
        parts = name.split("/")
        if len(parts) > MAX_DEPTH or not all(NAME.fullmatch(p) for p in parts):
            raise ValueError(f"file name not allowed: {name[:80]!r}")
        if not name.endswith(SUFFIXES) and not is_table(name):
            allowed = ", ".join((*SUFFIXES, *TABLES))
            raise ValueError(f"file type not allowed: {name!r}; use {allowed}")
        if name.casefold() in seen:
            raise ValueError(f"two files are named {name!r}")
        seen.add(name.casefold())
    folders = {n.rsplit("/", i)[0] for n in seen for i in range(1, n.count("/") + 1)}
    if clash := folders & seen:
        raise ValueError(f"{min(clash)!r} is both a file and a folder")


def store(root: Path, files: list[tuple[str, bytes]], find_designs) -> dict[str, Any]:
    """Save one uploaded project in a new folder; nothing stays behind if it is refused."""
    check_names([name for name, _ in files])
    if sum(len(content) for _, content in files) > MAX_UPLOAD_BYTES:
        raise ValueError("the upload is too large")
    dropped, safe = [], []
    for name, content in files:
        if is_table(name):
            content, left_out = clean_table(name, content)
            dropped += left_out
        safe.append((name, content))
    uploads = root / "uploads"
    uploads.mkdir(exist_ok=True)
    if uploads.resolve() != uploads:
        raise ValueError("the uploads folder may not be a link")
    folder = uploads / uuid.uuid4().hex[:12]
    folder.mkdir()
    try:
        for name, content in safe:
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.resolve().is_relative_to(folder):
                raise ValueError(f"file name not allowed: {name!r}")
            with target.open("xb") as out:
                out.write(content)
        found = find_designs(folder)
        if len(found) != 1:
            raise ValueError(f"expected the files of one design, found {len(found)} designs")
        path = Path(found[0]["path"]).relative_to(root).as_posix()
    except BaseException:
        shutil.rmtree(folder)
        raise
    return {**found[0], "path": path, "dropped": dropped}
