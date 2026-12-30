from __future__ import annotations

from typing import Any

from ...ingest.errors import IngestError, KicadCliMissing
from ...ingest.kicad_cli import find_kicad_cli, kicad_version

OLDEST = 8


def kicad_state() -> dict[str, Any]:
    """Whether KiCad is here. Only looks; its settings are not touched."""
    try:
        cli = find_kicad_cli()
    except KicadCliMissing as exc:
        return {"state": "Not installed", "version": None, "path": None, "problem": str(exc)}
    found = {"path": str(cli), "version": None, "problem": ""}
    try:
        version = kicad_version(cli)
        old = int(version.split(".")[0]) < OLDEST
    except (IngestError, OSError, ValueError):
        return found | {"state": "Does not answer", "problem": "It did not tell its version."}
    if old:
        return found | {"state": "Too old", "version": version,
                        "problem": f"freppy needs KiCad {OLDEST} or newer."}  # fmt: skip
    return found | {"state": "Connected", "version": version}
