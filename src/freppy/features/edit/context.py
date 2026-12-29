from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache, cached_property

from ...author.ampacity import widths_for
from ...author.copper import INNER
from ...author.edge import loop_of
from ...author.plan import Plan
from ...author.schemas import Idea
from ...author.toolkit import Toolkit, edge_room, gap_limit
from ...models import Design, Machine, Part
from ...parts import PartError, load_part
from ...route.verify import hole_gap


@cache
def library_yard(footprint: str | None) -> list | None:
    if not footprint or ":" not in footprint:
        return None
    try:
        return load_part(footprint).courtyard
    except (PartError, OSError, ValueError):
        return None


# What KiCad asks for when a board states no distance to the edge.
KICAD_EDGE_MM = 0.5


@dataclass
class Context:
    """What stays the same while a board is edited."""

    machine: Machine
    kind: str
    plan: Plan | None = None
    idea: Idea | None = None
    # The last board whose areas were checked, and what was found.
    areas_seen: tuple = (None, ())
    drawn_yards: dict[str, list] = field(default_factory=dict)
    toolkit: Toolkit = field(default_factory=Toolkit)

    def __post_init__(self) -> None:
        if self.machine.edge_clearance is None:
            self.machine = self.machine.model_copy(update={"edge_clearance": KICAD_EDGE_MM})

    def yard(self, part: Part) -> list | None:
        """The courtyard of a part in its own frame, or None if nobody knows it."""
        if part.ref in self.drawn_yards:
            return self.drawn_yards[part.ref]
        if self.plan and (own := self.plan.part(part.ref)):
            return own.shape.courtyard
        return library_yard(part.footprint)

    @cached_property
    def gap(self) -> float:
        return gap_limit(self.machine)

    @cached_property
    def hole_gap(self) -> float:
        return hole_gap(self.machine)

    @cached_property
    def edge(self) -> float:
        return edge_room(self.machine)

    @cached_property
    def router(self) -> Machine:
        return self.machine.model_copy(update={"edge_clearance": self.edge})

    @cached_property
    def widths(self) -> dict[str, float]:
        """Tracks that a known current needs wider than the machine's least."""
        found = widths_for(self.plan, self.machine) if self.plan else {}
        return {n: w for n, w in found.items() if w > self.machine.min_track}


def with_planes(design: Design) -> Design:
    """The board with its inner planes shown as full, as the router needs to see them."""
    if len(design.board.layers) < 3:
        return design
    loop = [(float(x), float(y)) for x, y in design.board.outline[0]]
    zones = [
        z.model_copy(update={"filled": {n: [loop] for n in z.layers}})
        if z.net and not z.keepout and not z.filled and set(z.layers) <= set(INNER) else z
        for z in design.board.zones
    ]  # fmt: skip
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})


def ring_of(outline, x: float, y: float) -> list[tuple[float, float]]:
    return [(round(px + x, 4), round(py + y, 4)) for px, py in loop_of(outline)]


def ms(seconds: float) -> float:
    return round(seconds * 1000, 1)

