from __future__ import annotations

import tempfile
from pathlib import Path

from ..export import fill_zones, write_kicad_pcb
from ..ingest import load
from ..models import Design, Machine, Zone


def _key(zone: Zone) -> tuple:
    corners = sorted((round(x, 2), round(y, 2)) for x, y in zone.polygon)
    return zone.net, *sorted(zone.layers), *corners


def fill(design: Design, machine: Machine) -> Design:
    """The board with the copper that KiCad fills into its zones. Raises ExportError without KiCad."""
    with tempfile.TemporaryDirectory(prefix="author-") as folder:
        raw, done = Path(folder) / "raw.kicad_pcb", Path(folder) / "done.kicad_pcb"
        write_kicad_pcb(design, raw, machine)
        fill_zones(raw, done)
        saved = load(done).board.zones
    # KiCad may reorder zones, so each is found again by its outline.
    fills = {_key(z): z.filled for z in saved}
    zones = [z.model_copy(update={"filled": fills.get(_key(z), {})}) for z in design.board.zones]
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})
