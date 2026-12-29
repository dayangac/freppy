from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache, cached_property

from ...author.ampacity import widths_for
from ...author.copper import INNER
from ...author.edge import loop_of
from ...author.gaps import OwnGaps, own_gaps, read_gaps
from ...author.plan import Plan
from ...author.schemas import Idea
from ...author.toolkit import Toolkit, edge_room, gap_limit
from ...export.source import board_tree
from ...ingest.sexpr import atoms, children
from ...machine import edge_limit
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


@dataclass
class Context:
    """What stays the same while a board is edited."""

    machine: Machine
    kind: str
    plan: Plan | None = None
    idea: Idea | None = None
    # What the footprints of a board without a plan ask for around their pads.
    asked: OwnGaps = field(default_factory=dict)
    # The last board whose areas were checked, and what was found.
    areas_seen: tuple = (None, ())
    drawn_yards: dict[str, list] = field(default_factory=dict)
    toolkit: Toolkit = field(default_factory=Toolkit)

    def __post_init__(self) -> None:
        if self.machine.edge_clearance is None:
            self.machine = self.machine.model_copy(update={"edge_clearance": edge_limit(self.machine)})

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
    def gaps(self) -> OwnGaps:
        """Pads whose footprint asks for more room than the machine does."""
        if self.plan:
            return own_gaps(self.plan, self.machine, self.toolkit.find_gaps)
        return {pad: gap for pad, gap in self.asked.items() if gap > self.machine.min_gap}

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


def gaps_of(design: Design) -> OwnGaps:
    """What KiCad's library says about the footprints of a board."""
    find = Toolkit().find_gaps
    return {
        (p.ref, number): gap
        for p in design.parts for number, gap in find(p.footprint or "").items()
    }  # fmt: skip


def gaps_in_file(design: Design) -> OwnGaps:
    """What the footprints in the user's own board file ask for around their pads."""
    found: OwnGaps = {}
    seen: set[str] = set()
    for node in children(board_tree(design) or [], "footprint", "module"):
        ref = _named(node, seen)
        few = [node[0], *children(node, "clearance", "pad")]
        found |= {(ref, number): gap for number, gap in read_gaps(_text(few)).items()}
    return found


def _named(node: list, seen: set[str]) -> str:
    """The reference as the board reader gives it, with a number behind one that comes again."""
    base = next((v[1] for n in children(node, "property", "fp_text")
                 if len(v := atoms(n)) > 1 and v[0].lower() == "reference"), "") or "unnamed"  # fmt: skip
    ref, n = base, 1
    while ref in seen:
        n += 1
        ref = f"{base}_{n}"
    seen.add(ref)
    return ref


def _text(node: list | str) -> str:
    if isinstance(node, str):
        return '"' + node.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"({' '.join(map(_text, node))})"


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

