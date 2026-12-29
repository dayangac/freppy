from __future__ import annotations

import shutil
from pathlib import Path

from pydantic import BaseModel

from ..export import ExportError
from ..ingest import IngestError
from ..ingest.kicad_files import locate
from ..models import Design
from .modules import Modules


class SchematicResult(BaseModel):
    """What became of the repairs in the user's schematic."""

    changed: list[str] = []
    notes: list[str] = []
    # New ERC messages, or None when ERC could not run.
    erc: list[str] | None = None
    # Why the schematic was not changed, and what the user must do in it.
    reason: str = ""
    steps: list[str] = []


def patch_schematic(
    modules: Modules, original: Design, repaired: Design, folder: Path
) -> SchematicResult | None:
    """Put all accepted repairs into a copy of the schematic; None without a schematic."""
    source = Path(original.source)
    if original.format != "kicad" or not source.is_file():
        return None
    try:
        project = locate(source)
    except IngestError:
        return None
    if project is None or project.schematic is None:
        return None
    steps = modules.schematic_steps(original, repaired)
    if not steps:
        return None
    # An interrupted run may have left files here.
    shutil.rmtree(folder, ignore_errors=True)
    try:
        made = modules.patch_kicad_sch(repaired, folder, original=original)
    except ExportError as exc:
        return SchematicResult(reason=str(exc), steps=steps)
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(folder, ignore_errors=True)
        return SchematicResult(reason=f"{type(exc).__name__}: {exc}", steps=steps)
    names = [path.relative_to(folder).as_posix() for path in made.changed]
    result = SchematicResult(changed=names, notes=made.notes)
    try:
        result.erc = [f"{f.title}: {f.detail}" for f in modules.new_erc(source, folder)]
    except Exception as exc:  # noqa: BLE001
        result.notes = [*result.notes, f"ERC could not run on the changed schematic: {exc}"]
    return result
