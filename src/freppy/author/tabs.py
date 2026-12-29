from __future__ import annotations

import re
import statistics

import numpy as np

from ..machine.shapes import Shape
from ..models import Finding, Model, PartFacts, Severity
from .errors import finding
from .heat import heat
from .plan import Plan, PlanPart
from .raster import STEP, Grid, pieces_of, spokes

# A pad this much bigger than the part's others, and at least this big, is there for heat.
RATIO, LEAST = 2.0, 4.0
ASSUMED = 100.0
STRIDE = 5
_UNIT = r"(mm|cm|in(?:ch(?:es)?)?|\"|”|″|'')"
_NUMBER = r"(\d+(?:\.\d+)?)"
_SIDES = re.compile(rf"{_NUMBER}\s*{_UNIT}?\s*[x×]\s*{_NUMBER}\s*{_UNIT}", re.IGNORECASE)
_SQUARE = re.compile(
    rf"{_NUMBER}[\s-]*(?:{_UNIT}\s*(?:2\b|²|\^2)|(?:sq(?:uare|\.)?[\s-]*){_UNIT})", re.IGNORECASE
)
_COPPER = re.compile(r"copper|heat\s*-?sink|\btab\b|(?:thermal|exposed)\s+pad", re.IGNORECASE)


class Tab(Model):
    """A pad that carries heat away, and the copper around it."""

    ref: str
    pin: str
    net: str
    wanted: float
    basis: str
    # Whether a small area matters: the part is known to run warm or its datasheet asks for copper.
    matters: bool
    pad: float
    copper: float


def _scale(unit: str) -> float:
    unit = unit.lower()
    return 1.0 if unit == "mm" else 10.0 if unit == "cm" else 25.4


def stated_area(facts: PartFacts | None) -> tuple[float, str] | None:
    """The copper area in mm² that a datasheet asks for around the part, and its words."""
    for item in facts.requirements if facts else ():
        text = item.requirement
        if not _COPPER.search(f"{item.name} {text}"):
            continue
        if found := _SIDES.search(text):
            wide, first, high, unit = found.groups()
            return float(wide) * _scale(first or unit) * float(high) * _scale(unit), text
        if found := _SQUARE.search(text):
            number, unit, other = found.groups()
            return float(number) * _scale(unit or other) ** 2, text
    return None


def tab_pin(part: PlanPart) -> str | None:
    """The surface pad that is much bigger than the part's others."""
    if part.ref[0] not in "UQD":
        return None
    sizes: dict[str, float] = {}
    for pad in part.shape.pads:
        if pad.number and any(n.endswith(".Cu") for n in pad.layers):
            size = 0.0 if pad.drill else pad.width * pad.height
            sizes[pad.number] = max(sizes.get(pad.number, 0), size)
    pads = [p.width * p.height for p in part.shape.pads if p.number in sizes and not p.drill]
    if len(pads) < 3:
        return None
    pin = max(sizes, key=sizes.get)
    rest = [s for s in pads if s < sizes[pin]]
    if not rest or sizes[pin] < max(LEAST, RATIO * statistics.median(rest)):
        return None
    return pin


def find_tabs(plan: Plan) -> list[Tab]:
    owner = plan.net_of()
    warm = {h.ref for h in heat(plan)}
    found = []
    for part in plan.parts:
        pin = tab_pin(part)
        net = owner.get((part.ref, pin)) if pin else None
        if net is None:
            continue
        stated = stated_area(plan.facts.get(part.ref))
        area, words = stated or (ASSUMED, "")
        size = round(max(p.width * p.height for p in part.shape.pads if p.number == pin), 1)
        found.append(
            Tab(ref=part.ref, pin=pin, net=net, wanted=round(area, 1), basis=words[:300],
                matters=bool(stated) or part.ref in warm, pad=size, copper=size)
        )  # fmt: skip
    return found


def shares(tabs: list[Tab]) -> float | None:
    """How much of the wanted copper the worst tab that matters has, up to 1."""
    parts = [min(1.0, t.copper / t.wanted) for t in tabs if t.matters]
    return round(min(parts), 4) if parts else None


def tab_findings(tabs: list[Tab]) -> list[Finding]:
    found = []
    for t in tabs:
        short = t.copper < 0.95 * t.wanted
        if t.basis and not short:
            continue
        why = (
            f"The datasheet says: {t.basis}" if t.basis
            else f"No copper area was found in its datasheet facts, so {t.wanted:g} mm² is assumed."
        )  # fmt: skip
        title = f"The tab of {t.ref} has {t.copper:.0f} mm² of copper"
        found.append(
            finding(
                "author.tab-copper",
                f"{title}, less than the {t.wanted:.0f} mm² {'asked for' if t.basis else 'assumed'}"
                if short else title,
                f"It is on net {t.net}. {why}",
                Severity.warning if short and t.matters else Severity.info,
                t.ref, is_gap=not t.basis, locations=[{"ref": t.ref, "pin": t.pin}],
            )
        )  # fmt: skip
    return found


def _size(pieces: np.ndarray, reached: set[int]) -> float:
    return float(np.isin(pieces, list(reached - {0})).sum() * STEP**2)


def joined_area(grid: Grid, pieces: np.ndarray, pads: list[tuple[Shape, float]]) -> float:
    """Fill in mm² that at least two spokes join to one of these pads."""
    found = [spokes(grid, pieces, shape, turn) for shape, turn in pads]
    return _size(pieces, {n for f in found if len(f) > 1 for n in f})


def grow(
    grid: Grid, free: np.ndarray, pads: list[Shape], wanted: float, crowded: np.ndarray
) -> tuple[tuple[int, int, int, int], float]:
    """A box of cells around the tab, grown towards free space until its copper is big enough.

    It enters `crowded` cells, where ground pads need their spokes, only when nothing else is left.
    Returns the box as first and last row and column, and the copper in it, pads included.
    """
    rows, cols = grid.shape
    spots = [spot for s in pads if (spot := grid.cell(*s.at))]
    i0, i1 = np.searchsorted(grid.xs, (min(s.box[0] for s in pads), max(s.box[2] for s in pads)))
    j0, j1 = np.searchsorted(grid.ys, (min(s.box[1] for s in pads), max(s.box[3] for s in pads)))
    j0, j1, i0, i1 = int(j0), int(min(j1, rows)), int(i0), int(min(i1, cols))

    def copper() -> float:
        inside = np.zeros(free.shape, int)
        inside[j0:j1, i0:i1] = pieces_of(free[j0:j1, i0:i1])
        return _size(inside, {int(inside[s]) for s in spots})

    have = copper()
    best = (j0, j1, i0, i1), have
    while have < wanted:
        sides = (
            (max(j0 - STRIDE, 0), j0, i0, i1), (j1, min(j1 + STRIDE, rows), i0, i1),
            (j0, j1, max(i0 - STRIDE, 0), i0), (j0, j1, i1, min(i1 + STRIDE, cols)),
        )  # fmt: skip
        open_sides = [s for s in sides if s[0] < s[1] and s[2] < s[3]]
        if not open_sides:
            break
        a, b, c, d = max(
            open_sides,
            key=lambda s: (
                not crowded[s[0]:s[1], s[2]:s[3]].any(), free[s[0]:s[1], s[2]:s[3]].mean()
            ),
        )  # fmt: skip
        j0, j1, i0, i1 = min(j0, a), max(j1, b), min(i0, c), max(i1, d)
        have = copper()
        # A box that grew without gaining copper only takes room from the ground area.
        if have > best[1] + 1:
            best = (j0, j1, i0, i1), have
    return best
