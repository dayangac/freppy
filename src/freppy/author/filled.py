from __future__ import annotations

import tempfile
from pathlib import Path

from ..export import fill_zones, write_kicad_pcb
from ..ingest import load
from ..models import Design, Machine, Zone


def _like(a: Zone, b: Zone) -> bool:
    """Whether KiCad saved zone `a` as `b`; coordinates may differ by a rounding step."""
    if (a.net, sorted(a.layers)) != (b.net, sorted(b.layers)):
        return False
    return all(
        abs(f(p[k] for p in a.polygon) - f(p[k] for p in b.polygon)) < 0.02
        for k in (0, 1) for f in (min, max)
    )  # fmt: skip


def fill(design: Design, machine: Machine) -> Design:
    """The board with the copper that KiCad fills into its zones. Raises ExportError without KiCad."""
    with tempfile.TemporaryDirectory(prefix="author-") as folder:
        raw, done = Path(folder) / "raw.kicad_pcb", Path(folder) / "done.kicad_pcb"
        write_kicad_pcb(design, raw, machine)
        fill_zones(raw, done)
        saved = load(done).board.zones
    # KiCad may reorder zones, so each is found again by its outline.
    zones = []
    for zone in design.board.zones:
        same = next((s for s in saved if _like(zone, s)), None)
        zones.append(zone.model_copy(update={"filled": same.filled if same else {}}))
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})
