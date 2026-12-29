from __future__ import annotations

from collections.abc import Collection

from ..machine.check import check_machine
from ..machine.shapes import (
    Shape,
    board_shapes,
    bores,
    close_pairs,
    drawings,
    fills,
    groups,
    keepouts,
    ties,
)
from ..models import Design, Finding, Location, Machine, Node, Severity

# Placement or footprint faults outside copper spacing do not make a routing incomplete.
SPACING = {
    "machine.gap", "machine.uncut_gap", "machine.edge", "machine.track", "machine.hole_gap",
}  # fmt: skip
# KiCad's own default, used when the maker publishes nothing.
HOLE_GAP = 0.25


def hole_gap(machine: Machine) -> float:
    return HOLE_GAP if machine.min_hole_gap is None else machine.min_hole_gap


def _near_holes(design: Design, limit: float) -> list[tuple[Shape, Shape, float]]:
    """Tracks and vias nearer than `limit` to a hole of another net, as (copper, hole, gap)."""
    shapes = board_shapes(design)
    copper = [s for s in shapes if s.kind in ("track", "via")]
    holes = [s for s in shapes if s.kind == "hole"] + bores(design)
    both = copper + holes
    pairs = close_pairs(
        both,
        limit - 1e-4,
        lambda a, b: a.kind != "hole" and b.kind == "hole" and (a.net is None or a.net != b.net),
    )
    return [(both[i], both[j], d) for i, j, d in pairs]


def _hole_findings(design: Design, machine: Machine) -> list[Finding]:
    """`check_machine` judges a published limit; without one, KiCad's default earns a warning."""
    if machine.min_hole_gap is not None:
        return []
    worst: dict[tuple[str, str], tuple[float, Shape, Shape]] = {}
    for copper, hole, gap in _near_holes(design, HOLE_GAP):
        key = (copper.label, hole.label)
        if key not in worst or gap < worst[key][0]:
            worst[key] = (gap, copper, hole)
    return [
        Finding(
            id=f"route.hole_gap-{a}-{b}",
            rule="route.hole_gap",
            severity=Severity.warning,
            title=f"{a} is too close to the {b}",
            detail=f"The gap to the edge of the hole is {gap:.3f} mm; KiCad's default limit is "
            f"{HOLE_GAP:g} mm. {machine.name} publishes none.",
            locations=[
                Location(net=copper.net, x=copper.at[0], y=copper.at[1]),
                Location(ref=hole.ref, pin=hole.pin or None, net=hole.net, x=hole.at[0],
                         y=hole.at[1]),
            ],
        )
        for (a, b), (gap, copper, hole) in sorted(worst.items())
    ]  # fmt: skip


def unrouted(design: Design) -> list[tuple[str, Node, Node]]:
    """Missing links per net, from exact copper overlap; N separate groups give N-1 links."""
    if design.board is None:
        return []
    shapes = board_shapes(design) + drawings(design) + fills(design.board)
    group = groups(shapes, ties(design))
    nets: dict[str, dict[int, list[int]]] = {}
    for i, s in enumerate(shapes):
        if s.kind == "pad" and s.net is not None:
            nets.setdefault(s.net, {}).setdefault(group[i], []).append(i)
    missing = []
    for net, parts in sorted(nets.items()):
        islands = list(parts.values())
        joined, islands = islands[:1], islands[1:]
        while islands:
            _, a, b, k = min(
                (
                    (shapes[a].at[0] - shapes[b].at[0]) ** 2
                    + (shapes[a].at[1] - shapes[b].at[1]) ** 2,
                    a,
                    b,
                    k,
                )
                for k, island in enumerate(islands)
                for b in island
                for done in joined
                for a in done
            )
            one, two = (Node(ref=shapes[i].ref, pin=shapes[i].pin) for i in (a, b))
            missing.append((net, one, two))
            joined.append(islands.pop(k))
    return missing


def verify(
    design: Design,
    machine: Machine,
    nets: Collection[str] | None = None,
    known: Collection[Finding] = (),
) -> tuple[bool, list[tuple[str, Node, Node]], list[Finding]]:
    """Judge a routed board from its geometry alone: complete, missing links, findings.

    With `nets`, only links of those nets count. Findings in `known` are left out.
    """
    missing = [link for link in unrouted(design) if nets is None or link[0] in nets]
    old = {(f.id, f.detail) for f in known}
    findings = [
        f
        for f in check_machine(design, machine) + _hole_findings(design, machine)
        if (f.id, f.detail) not in old
    ]
    for net, a, b in missing:
        findings.append(
            Finding(
                id=f"route.unrouted-{net}-{a.ref}.{a.pin}-{b.ref}.{b.pin}",
                rule="route.unrouted",
                severity=Severity.error,
                title=f"{net} is not fully connected",
                detail=f"No copper joins {a.ref}.{a.pin} to {b.ref}.{b.pin}.",
                locations=[
                    Location(ref=a.ref, pin=a.pin, net=net),
                    Location(ref=b.ref, pin=b.pin, net=net),
                ],
            )
        )
    bad = any(f.rule in SPACING and f.severity == Severity.error for f in findings)
    return not missing and not bad, missing, findings


def faulty_tracks(
    design: Design, gap: float, holes: float, fixed: int, fixed_vias: int
) -> set[tuple[str, int]]:
    """New tracks and vias that crowd foreign copper, holes or keep-outs, as (kind, index)."""
    shapes = board_shapes(design) + drawings(design)

    def new(s: Shape) -> bool:
        return s.kind == "track" and s.index >= fixed or s.kind == "via" and s.index >= fixed_vias

    bad = set()
    for i, j, _ in close_pairs(
        shapes, gap - 1e-4, lambda a, b: a.net != b.net and (new(a) or new(b))
    ):
        s = shapes[i] if new(shapes[i]) else shapes[j]
        bad.add((s.kind, s.index))
    for copper, hole, _ in _near_holes(design, holes):
        if new(copper):
            bad.add((copper.kind, copper.index))
        elif hole.ref is None and hole.index >= fixed_vias:
            bad.add(("via", hole.index))
    shapes += keepouts(design.board)
    for i, _, _ in close_pairs(shapes, -1e-4, lambda a, b: new(a) and b.kind == "keepout"):
        bad.add((shapes[i].kind, shapes[i].index))
    return bad
