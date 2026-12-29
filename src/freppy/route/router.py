from __future__ import annotations

import random
import re
import time
from collections.abc import Collection

import numpy as np

from ..ingest import NEEDS_REFILLING
from ..machine.shapes import (
    OUTER,
    Shape,
    board_shapes,
    bores,
    close_pairs,
    copper_layers,
    keepouts,
    on_layers,
    outline_edges,
)
from ..models import Design, Finding, Location, Machine, RouteResult, Severity, Zone
from .cleanup import lay_copper
from .negotiate import Box, Negotiator, Rules, net_ids
from .search import Budget
from .verify import faulty_tracks, hole_gap, verify

SUPPLY = re.compile(
    r"^[+-]?\d+(\.\d+)?V\d*|(^|[^A-Z])[ADP]?(GND|VCC|VDD|VSS|VEE|VIN|VOUT|VBAT|VBUS|VSYS)", re.IGNORECASE
)
ROUNDS = 30
# Search steps for one board, over all attempts.
WORK = 6_000_000
# Room around the named nets that a partial reroute looks at first.
MARGIN_MM = 15
# No common pour clearance is wider, so copper farther away leaves a fill as it was.
POUR_REACH_MM = 1.0
MAX_CELLS = 400_000


def supply_nets(design: Design) -> set[str]:
    """Nets named like a supply, or driven by a pin that is a supply output."""
    found = {n.name for n in design.nets if SUPPLY.search(n.name.rsplit("/", 1)[-1])}
    if design.board:
        found |= {
            p.net for p in design.board.pads if p.net and SUPPLY.search(p.net.rsplit("/", 1)[-1])
        }
    found |= {
        pin.net
        for part in design.parts
        for pin in part.pins
        if pin.net and pin.etype == "power_out"
    }
    return found


def _rules(machine: Machine) -> list[Rules]:
    """Comfortable sizes first, then sizes nearer the machine's limits for tight boards."""
    tool = machine.tool_diameter or 0
    gap = max(machine.min_gap, tool)
    ring = machine.min_annular if machine.min_via_annular is None else machine.min_via_annular
    # Without a published limit, keep KiCad's default.
    edge = max(gap, 0.5 if machine.edge_clearance is None else machine.edge_clearance)
    found = []
    for width, space, hole, rim in ((0.2, 0.2, 0.3, 0.15), (0.13, 0.13, 0.3, 0.1)):
        drill = max(machine.min_drill, hole)
        # A wide enough ring keeps every other net off the hole of a new via.
        rim = max(rim, hole_gap(machine) - max(gap, space))
        rules = Rules(
            width=max(machine.min_track, width),
            gap=max(gap, space),
            via_size=round(drill + 2 * max(ring or 0, rim), 4),
            via_drill=drill,
            edge=edge,
            hole_gap=hole_gap(machine),
        )
        if rules not in found:
            found.append(rules)
    return found


def _routing_layers(design: Design, machine: Machine, stack: list[str]) -> list[str]:
    outer = [n for n in OUTER if n in stack] or stack[:1]
    # Without plating a via or a pad cannot be trusted to join the two sides.
    if machine.max_layers > 1 and machine.plated_holes and len(outer) > 1:
        return outer
    sides = [
        name
        for pad in design.board.pads
        if not pad.drill
        for name in outer
        if name in pad.layers
    ]
    if sides:
        return [max(outer, key=sides.count)]
    return outer[-1:]


def _note(rule: str, title: str, detail: str) -> Finding:
    return Finding(id=rule, rule=rule, severity=Severity.warning, title=title, detail=detail)


def _refill(design: Design, tracks: int, vias: int) -> tuple[Design, list[Finding]]:
    """Drop the fills that new copper made stale, and say which pours must be filled again."""
    board = design.board
    new = [
        s
        for s in board_shapes(design)
        if s.kind == "track" and s.index >= tracks or s.kind == "via" and s.index >= vias
    ]
    stack = copper_layers(board)
    stale: dict[int, Zone] = {}
    for i, zone in enumerate(board.zones):
        if zone.keepout or len(zone.polygon) < 3:
            continue
        area = Shape("zone", zone.net, tuple(map(tuple, zone.polygon)), 0.0,
                     on_layers(zone.layers, stack))  # fmt: skip
        if close_pairs([area, *new], POUR_REACH_MM, lambda a, b: a.kind == "zone"):
            stale[i] = zone
    if not stale:
        return design, []
    zones = [
        z.model_copy(update={"filled": {}}) if i in stale else z for i, z in enumerate(board.zones)
    ]
    names = sorted({f"net {z.net}" if z.net else "no net" for z in stale.values()})
    lines = [f"{NEEDS_REFILLING} {name}" for name in names]
    design = design.model_copy(
        update={
            "board": board.model_copy(update={"zones": zones}),
            "warnings": design.warnings + [x for x in lines if x not in design.warnings],
        }
    )
    return design, [
        Finding(
            id=f"route.refill-{name}",
            rule="route.refill",
            severity=Severity.warning,
            title=f"Refill the pour on {name}",
            detail="New tracks or vias pass through or beside this pour, so its saved fill was "
            "dropped. Without a refill the board has no copper there.",
            locations=[Location(net=name.removeprefix("net "))] if name != "no net" else [],
        )
        for name in names
    ]


def _board_box(design: Design, shapes: list[Shape]) -> Box:
    points = [p for loop in design.board.outline for p in loop]
    points = points or [(s.box[k], s.box[k + 1]) for s in shapes for k in (0, 2)]
    (x0, y0), (x1, y1) = np.min(points, axis=0), np.max(points, axis=0)
    return float(x0), float(y0), float(x1), float(y1)


def _area(box: Box) -> float:
    return (box[2] - box[0] + 1) * (box[3] - box[1] + 1)


def _windows(design: Design, shapes: list[Shape], nets: set[str] | None) -> list[Box | None]:
    """Where to route: near the named nets first, where a fine grid is affordable, then anywhere."""
    if nets is None:
        return [None]
    whole = _board_box(design, shapes)
    boxes = np.array([s.box for s in shapes if s.kind == "pad" and s.net in nets])
    low, high = boxes[:, :2].min(0) - MARGIN_MM, boxes[:, 2:].max(0) + MARGIN_MM
    near = (*map(max, whole[:2], low), *map(min, whole[2:], high))
    return [near, None] if _area(near) < 0.7 * _area(whole) else [None]


def route(
    design: Design,
    machine: Machine,
    *,
    seed: int = 0,
    timeout: float = 60,
    nets: Collection[str] | None = None,
) -> RouteResult:
    """Route the unconnected nets of a placed board and judge the result from its geometry.

    Copper already on the board is kept exactly as it is. With `nets`, only those nets get new
    copper: `unrouted` and `complete` speak about them alone, and `findings` leaves out faults
    that the board had before. Nets with fewer than two separate pads need nothing.

    Tracks may cross the pour of another net. That pour then loses its saved fill, and a
    `route.refill` finding and a line in `Design.warnings` ask for a new one. A net joined only by
    pours gets tracks. The search stops after a fixed
    amount of work, so the same seed gives the same board on any machine. `timeout` is a safety
    stop; when it fires, a `route.timeout` finding says so.
    """
    if isinstance(nets, str):
        raise TypeError("nets must be a collection of net names, not one string")
    began = time.monotonic()
    nets = None if nets is None else set(nets)
    work = design.model_copy(deep=True)
    if work.board is None:
        finding = _note("route.no_board", "Nothing to route", "The design has no board.")
        return RouteResult(design=work, complete=False, findings=[finding])
    # The rest of the time goes to cleaning up and checking.
    budget = Budget(WORK, began + 0.9 * timeout)
    board = work.board
    known = [] if nets is None else verify(work, machine, ())[2]
    done, missing, findings = verify(work, machine, nets, known)
    best = (len(missing), 0.0, work, done, missing, findings)

    if missing and timeout > 0:
        stack = copper_layers(board)
        layers = _routing_layers(work, machine, stack)
        shapes = board_shapes(work) + bores(work) + keepouts(board)
        ids = net_ids(shapes)
        edges = outline_edges(board)
        supplies = supply_nets(work)
        windows = _windows(work, shapes, nets)
        attempts = [
            (window, last, attempt)
            for window in windows
            for listed in [
                list(_attempts(machine, _area(window or _board_box(work, shapes))))
            ]
            for last in [listed[-1][1]]
            for attempt in (listed[:-2] if window else listed)
        ]
        for number, (window, finest, (rules, step, bias)) in enumerate(attempts):
            if number and budget.spent:
                break
            # The search near the nets must leave work to try the whole board.
            budget.cap = WORK // 2 if window else WORK
            if budget.used >= budget.cap:
                continue
            plan = Negotiator(
                board, shapes, stack, layers, rules, step,
                random.Random(f"{seed}/{number}"), budget, bias, nets, window,
            )  # fmt: skip
            # A finer grid follows, and it may reach pads that this one cannot.
            if step > finest and plan.sealed():
                continue
            jobs = plan.run(ROUNDS)
            wide = {name: max(0.5, 2 * rules.width) for name in supplies}
            tracks, vias = lay_copper(
                plan, jobs, shapes, ids, edges, stack, rules, wide, budget
            )
            trial = work.model_copy(
                update={
                    "board": board.model_copy(
                        update={"tracks": board.tracks + tracks, "vias": board.vias + vias}
                    )
                }
            )
            trial = _drop_faults(trial, machine, len(board.tracks), len(board.vias))
            trial, refill = _refill(trial, len(board.tracks), len(board.vias))
            done, missing, findings = verify(trial, machine, nets, known)
            findings += refill
            size = sum(abs(t.x1 - t.x2) + abs(t.y1 - t.y2) for t in tracks) + 5 * len(vias)
            # The untouched board ranks last at equal links, so partial copper is kept.
            if best[1] == 0 or (len(missing), size) < best[:2]:
                best = (len(missing), size, trial, done, missing, findings)
            if not missing:
                break
    _, _, result, done, missing, findings = best
    if budget.late:
        findings = [
            *findings,
            _note(
                "route.timeout",
                "The time limit stopped the router",
                f"The limit of {timeout:g} s ran out before the search was finished. "
                "Another run may give a different board; allow more time for a repeatable one.",
            ),
        ]
    return RouteResult(
        design=result,
        complete=done,
        unrouted=missing,
        findings=findings,
        seconds=round(time.monotonic() - began, 3),
    )


def _attempts(machine: Machine, area: float):
    finest = max(0.1, (area / MAX_CELLS) ** 0.5)
    rules = _rules(machine)
    for sizes in rules:
        if finest < 0.2:
            yield sizes, 0.2, 1.2
        yield sizes, finest, 1.2
    yield rules[-1], finest, 1.0
    yield rules[-1], finest, 1.5


def _drop_faults(design: Design, machine: Machine, tracks: int, vias: int) -> Design:
    """Remove any new copper that breaks a machine limit; a missing link beats a short."""
    gap = max(machine.min_gap, machine.tool_diameter or 0)
    while bad := faulty_tracks(design, gap, hole_gap(machine), tracks, vias):
        board = design.board
        board = board.model_copy(
            update={
                "tracks": [t for i, t in enumerate(board.tracks) if ("track", i) not in bad],
                "vias": [v for i, v in enumerate(board.vias) if ("via", i) not in bad],
            }
        )
        design = design.model_copy(update={"board": board})
    return design
