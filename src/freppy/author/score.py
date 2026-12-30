
from __future__ import annotations

import math

from ..checks.names import is_ground, is_power_pin
from ..models import Design, Machine
from .copper import WIRE_LINK
from .edge import area_of
from .gaps import CONTACT_GAPS
from .plan import Plan, part_area
from .toolkit import Toolkit, gap_limit

# `tabs` is 0 or less: a hot tab that lacks copper costs up to 10 points.
WEIGHTS = {
    "wire": 0.30, "vias": 0.15, "area": 0.20, "slack": 0.15, "decoupling": 0.20, "tabs": 0.10,
}  # fmt: skip
# Points for each pair of nets that is nearer than its voltage asks for.
TIGHT_COST = 10


def links(plan: Plan) -> int:
    return max(1, sum(len(pins) - 1 for pins in plan.nets.values()))


def decoupling(plan: Plan, design: Design) -> float | None:
    """Mean distance in mm from supply pins to the nearest capacitor on the same net."""
    owner = plan.net_of()
    spots: dict[tuple[str, str], tuple[float, float]] = {}
    for pad in design.board.pads:
        spots.setdefault((pad.ref, pad.number), (pad.x, pad.y))
    caps: dict[str, list[tuple[float, float]]] = {}
    for part in plan.parts:
        numbers = part.numbers
        nets = [owner.get((part.ref, n)) for n in numbers]
        capacitor = part.ref[0] == "C" and part.ref[1:].isdigit() and len(numbers) == 2
        if not capacitor or not any(is_ground(n) for n in nets):
            continue
        for number, net in zip(numbers, nets, strict=True):
            if net and not is_ground(net) and (part.ref, number) in spots:
                caps.setdefault(net, []).append(spots[part.ref, number])
    gaps = []
    for part in plan.parts:
        for n in part.numbers:
            power = part.pin_types.get(n) in ("power_in", "power_out") or is_power_pin(
                part.pin_name(n)
            )
            near = caps.get(owner.get((part.ref, n), ""))
            if power and near and (part.ref, n) in spots:
                gaps.append(min(math.dist(spots[part.ref, n], c) for c in near))
    return sum(gaps) / len(gaps) if gaps else None


def slack(design: Design, machine: Machine, toolkit: Toolkit) -> float:
    """Room beyond the machine's limits: 0 is exactly at a limit, 1 is twice the limit or more."""
    limit = gap_limit(machine)
    shapes, pairs = toolkit.pairs(design, 2 * limit)
    ratios = [2.0]
    for i, j, gap in pairs:
        a, b = shapes[i], shapes[j]
        if a.net != b.net and not (a.ref is not None and a.ref == b.ref):
            ratios.append(gap / limit)
    ratios += [t.width / machine.min_track for t in design.board.tracks]
    if machine.edge_clearance:
        ratios += [d / machine.edge_clearance for d in toolkit.edge_gaps(design)]
    return min(1.0, max(0.0, min(ratios) - 1))


def measure(plan: Plan, design: Design, machine: Machine, toolkit: Toolkit) -> dict[str, float]:
    board = design.board
    found = {
        "wire_mm": sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in board.tracks),
        "vias": len(board.vias),
        "area_mm2": area_of(board.outline[0]),
        "slack": slack(design, machine, toolkit),
    }
    if machine.max_layers == 1:
        found["wire_links"] = sum(p.value == WIRE_LINK for p in design.parts)
    near = decoupling(plan, design)
    if near is not None:
        found["decoupling_mm"] = near
    return {k: round(float(v), 4) for k, v in found.items()}


def unpublished(machine: Machine) -> list[str]:
    """Limits the maker does not publish, so nothing here is scored or judged against them."""
    names = {"edge_clearance": "copper to board edge", "min_annular": "copper ring around holes"}
    return [text for name, text in names.items() if getattr(machine, name) is None]


def terms(plan: Plan, metrics: dict[str, float]) -> dict[str, float]:
    need = links(plan)
    near = metrics.get("decoupling_mm")
    return {
        "wire": need / (need + metrics["wire_mm"] / 8),
        "vias": need / (need + 2 * metrics["vias"] + 4 * metrics.get("wire_links", 0)),
        "area": min(1.0, 1.4 * part_area(plan) / metrics["area_mm2"]),
        "slack": metrics["slack"],
        "decoupling": 1.0 if near is None else 2 / (2 + near),
        "tabs": metrics.get("tab_copper", 1.0) - 1,
    }


def score(plan: Plan, metrics: dict[str, float]) -> float:
    value = 100 * sum(WEIGHTS[k] * v for k, v in terms(plan, metrics).items())
    lost = 1 - metrics.get("contact_gap", CONTACT_GAPS[0]) / CONTACT_GAPS[0]
    return round(max(0.0, value - TIGHT_COST * (metrics.get("voltage_gaps", 0) + lost)), 3)


_WHY = {
    "wire": ("wire_mm", "Longer tracks: {0:.1f} mm against {1:.1f} mm"),
    "vias": ("vias", "More vias: {0:.0f} against {1:.0f}"),
    "area": ("area_mm2", "Bigger board: {0:.0f} mm2 against {1:.0f} mm2"),
    "slack": ("slack", "Less room beyond the machine limits: {0:.0%} against {1:.0%}"),
    "decoupling": (
        "decoupling_mm", "Capacitors further from supply pins: {0:.1f} mm against {1:.1f} mm"
    ),
    "tabs": ("tab_copper", "Less copper on a heat tab: {0:.0%} against {1:.0%} of what it needs"),
}  # fmt: skip


def why_worse(plan: Plan, loser: dict[str, float], winner: dict[str, float]) -> str:
    """The term that cost a legal board most against the winner."""
    mine, best = terms(plan, loser), terms(plan, winner)
    loss = {k: WEIGHTS[k] * (best[k] - mine[k]) for k in WEIGHTS}
    worst = max(loss, key=loss.get)
    if loss[worst] <= 1e-6:
        return "Scores the same; the earlier candidate is kept"
    name, text = _WHY[worst]
    if worst == "vias" and "wire_links" in loser:
        name, text = "wire_links", "More wire links: {0:.0f} against {1:.0f}"
    return text.format(loser[name], winner[name])
