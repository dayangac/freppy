from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from ...parts import search_parts
from ...parts.kicad import find_footprint, project_folder
from ...review.fetch import write_atomic
from .errors import ConvertError
from .formats import write
from .model import Component, filename
from .prove import prove

KEEP = 60
_ID = re.compile(r"[0-9a-f]{20}")


class Shelf:
    """Dropped files under `.freppy/convert` and the user's own parts under `.freppy/parts`."""

    def __init__(self, root: Path) -> None:
        self.files = Path(root).absolute() / ".freppy" / "convert"
        self.own = project_folder(root)

    def put(self, content: bytes, name: str) -> str:
        name = filename(name.replace("\\", "/").rpartition("/")[2])
        key = hashlib.sha256(name.encode() + b"\0" + content).hexdigest()[:20]
        folder = self.files / key
        write_atomic(folder / "content", content)
        write_atomic(folder / "about.json", json.dumps({"name": name}).encode())
        self._tidy()
        return key

    def get(self, key: str) -> tuple[bytes, str]:
        if not _ID.fullmatch(key):
            raise ConvertError("no such file")
        folder = self.files / key
        try:
            name = json.loads((folder / "about.json").read_bytes())["name"]
            content = (folder / "content").read_bytes()
            os.utime(folder)
        except (OSError, ValueError, KeyError, TypeError):
            raise ConvertError("the file is gone; drop it again") from None
        return content, str(name)

    def _tidy(self) -> None:
        with contextlib.suppress(OSError):
            rows = [p for p in self.files.iterdir() if _ID.fullmatch(p.name)]
            rows.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for old in rows[KEEP:]:
                shutil.rmtree(old, ignore_errors=True)

    def save(
        self, part: Component, name: str, *, replace: bool = False, confirmed: bool = False
    ) -> str:
        """Keep a part as a KiCad file that `search_parts` finds, after KiCad has read it."""
        name = filename(name.strip())
        source = f"project:{name}"
        target = self.own / f"{name}.kicad_mod"
        taken = find_footprint("project", name)
        if taken and taken != target:
            raise ConvertError(f"an installed library already has {source}; choose another name")
        others = [p.stem for p in self.own.glob("*.kicad_mod")] if self.own.is_dir() else []
        same = next((n for n in others if n.casefold() == name.casefold()), None)
        if same and not replace:
            raise ConvertError(f"you already have a part {same}")
        kept = part.model_copy(update={
            "shape": part.shape.model_copy(update={"name": name}),
            "unproven": "" if confirmed else part.unproven,
        })  # fmt: skip
        output = write(kept, "kicad")
        proof = prove(kept, output)
        if proof.status == "differs":
            raise ConvertError("KiCad reads this part differently, so it was not saved")
        write_atomic(target, output.text.encode())
        return source

    def library_twin(self, name: str) -> str | None:
        """An installed part of the same name, so that nobody mixes them up."""
        wanted = filename(name).casefold()
        return next(
            (h.source for h in search_parts(name, 20)
             if h.kind == "kicad" and h.name.casefold() == wanted), None)  # fmt: skip
