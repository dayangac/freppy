from __future__ import annotations

import re
from functools import lru_cache

from ..checks.spacing import search_gaps
from ..ingest.errors import IngestError
from ..ingest.sexpr import atoms, child, children, numbers, parse
from ..models import Design, Finding, Machine
from ..parts.kicad import find_footprint
from .errors import finding
from .plan import Plan

# Tried in turn around switched contacts whatever they carry, as people put mains on them. The first is
# what the table asks for up to 500 V, so for function at the peak of 230 V; the last for up to 150 V.
CONTACT_GAPS = (2.5, 1.25, 0.64)
OwnGaps = dict[tuple[str, str], float]
VOLTAGE_RULES = ("contact-spacing", "voltage-spacing", "voltage-not-known", "mains-not-checked")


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


def with_volts(design: Design, gaps: OwnGaps, more: dict[str, float] | None = None) -> OwnGaps:
    """The gaps of footprints and those that known voltages ask for, the larger one where both do.

    `more` gives nets that keep a gap for another reason.
    """
    wide = search_gaps(design, more)
    return wide | {k: max(gap, wide.get(k, wide.get(("", _net(design, k)), 0))) for k, gap in gaps.items()}


def _net(design: Design, pin: tuple[str, str]) -> str | None:
    return next((p.net for p in design.board.pads if (p.ref, p.number) == pin), None)


def contact_distance(design: Design, contacts: dict[str, set[str]], pairs) -> float:
    """How near other copper comes to switched contacts, up to CONTACT_GAPS[0]; pads of one part do not count."""
    nets = set().union(*contacts.values())
    shapes, close = pairs(design, CONTACT_GAPS[0])
    return round(min((
        gap for i, j, gap in close
        if "hole" not in (shapes[i].kind, shapes[j].kind) and (shapes[i].net in nets) != (shapes[j].net in nets)
        and not (shapes[i].ref and shapes[i].ref == shapes[j].ref)
    ), default=CONTACT_GAPS[0]), 3)  # fmt: skip


def voltage_findings(design: Design, facts: dict, toolkit) -> list[Finding]:
    """What the circuit checks say about the gaps beside high voltages."""
    return [f for f in toolkit.circuit_check(design, facts) if f.rule in VOLTAGE_RULES]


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
