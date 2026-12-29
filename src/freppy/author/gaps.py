from __future__ import annotations

import re
from functools import lru_cache

from ..ingest.errors import IngestError
from ..ingest.sexpr import atoms, child, children, numbers, parse
from ..models import Design, Finding, Machine
from ..parts.kicad import find_footprint
from .errors import finding
from .plan import Plan

OwnGaps = dict[tuple[str, str], float]


def _value(node) -> float:
    found = child(node, "clearance")
    return (numbers(found) or [0.0])[0] if found else 0.0


def read_gaps(text: str) -> dict[str, float]:
    """The clearance in mm that a footprint asks for around its own pads, by pad number."""
    tree = parse(text)
    whole, found = _value(tree), {}
    for pad in children(tree, "pad"):
        number = (atoms(pad) or [""])[0]
        gap = _value(pad) or whole
        if gap > 0 and re.search(r"\w", number):
            found[number] = max(gap, found.get(number, 0))
    return found


@lru_cache(maxsize=512)
def find_gaps(source: str) -> dict[str, float]:
    library, _, name = source.partition(":")
    path = find_footprint(library, name) if name else None
    if path is None:
        return {}
    try:
        return read_gaps(path.read_text(encoding="utf-8", errors="replace"))
    except (IngestError, OSError, ValueError, IndexError):
        return {}


def own_gaps(plan: Plan, machine: Machine, find) -> OwnGaps:
    """Pads whose footprint asks for more room than the machine does."""
    return {
        (p.ref, number): gap
        for p in plan.parts for number, gap in find(p.source).items() if gap > machine.min_gap
    }  # fmt: skip


def crowded(design: Design, gaps: OwnGaps, pairs) -> list[Finding]:
    """Copper nearer to a pad than its footprint allows."""
    if not gaps:
        return []
    shapes, close = pairs(design, max(gaps.values()))
    worst: dict[tuple[str, str], tuple[float, str, str | None]] = {}
    for a, b, gap in close:
        for pad, other in ((shapes[a], shapes[b]), (shapes[b], shapes[a])):
            key = (pad.ref, pad.pin)
            if pad.kind != "pad" or other.kind == "hole" or pad.net and pad.net == other.net:
                continue
            # Pads of one part keep the distance their maker drew.
            if other.kind == "pad" and other.ref == pad.ref:
                continue
            if key in gaps and gap < gaps[key] - 1e-3 and gap < worst.get(key, (9.0,))[0]:
                worst[key] = (gap, other.label, pad.net)
    return [
        finding(
            "author.own-clearance", f"{ref}.{pin} and {other} are {gap:.2f} mm apart",
            f"The footprint of {ref} asks for {gaps[ref, pin]:g} mm around this pad.",
            key=f"{ref}.{pin}", locations=[{"ref": ref, "pin": pin, "net": net}],
        )
        for (ref, pin), (gap, other, net) in sorted(worst.items())
    ]  # fmt: skip
