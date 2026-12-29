from __future__ import annotations

import json
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from ..models import Design, Machine


def _number(value: Any) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def _clearance(project: Path, nets: set[str]) -> float:
    """The largest clearance that the net classes of a KiCad project ask for these nets."""
    try:
        found = json.loads(project.with_suffix(".kicad_pro").read_bytes())
        rules = found.get("board", {}).get("design_settings", {}).get("rules") or {}
        settings = found.get("net_settings") or {}
        classes = {c["name"]: _number(c.get("clearance")) for c in settings.get("classes") or []}
        names = {"Default"}
        for entry in settings.get("netclass_patterns") or []:
            if any(fnmatchcase(net, entry["pattern"]) for net in nets):
                names.add(entry["netclass"])
        for net, given in (settings.get("netclass_assignments") or {}).items():
            if net in nets:
                names.update([given] if isinstance(given, str) else given or [])
        return max(_number(rules.get("min_clearance")), *(classes.get(n, 0.0) for n in names))
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return 0.0


def board_limits(design: Design, project: Path | None, machine: Machine, nets: set[str]) -> Machine:
    """The machine, narrowed to how this board is already drawn, so new copper fits in with it."""
    board = design.board
    widths = [t.width for t in board.tracks if t.net in nets] or [t.width for t in board.tracks]
    limits: dict[str, float] = {}
    if widths:
        limits["min_track"] = min(widths)
    if board.vias:
        via = min(board.vias, key=lambda v: (v.size, v.drill))
        limits |= {"min_drill": via.drill, "min_via_annular": (via.size - via.drill) / 2}
    if project and (clearance := _clearance(project, nets)):
        limits["min_gap"] = clearance
    return machine.model_copy(update=limits)
