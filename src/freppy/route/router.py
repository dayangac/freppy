from __future__ import annotations

import random
import re
import time
from collections.abc import Collection, Mapping, Sequence

import numpy as np

from ..ingest import NEEDS_REFILLING
from ..machine import edge_limit
from ..machine.shapes import (
    OUTER,
    Shape,
    board_shapes,
    bores,
    close_pairs,
    copper_layers,
    drawings,
    fills,
    keepouts,
    on_layers,
    outline_edges,
    ties,
)
from ..models import (
    Design,
    Finding,
    Location,
    Machine,
    Part,
    RouteResult,
    Severity,
    Track,
    Via,
    Zone,
)
from .cleanup import join_close_pads, lay_copper
from .jumpers import add_wires, describe
from .negotiate import WEIGHT, Box, Negotiator, Rules, net_ids
from .search import Budget
from .verify import SPACING, faulty_tracks, hole_gap, verify
from .wide import add_necks, wide_machine

SUPPLY = re.compile(
    r"^[+-]?\d+(\.\d+)?V\d*|(^|[^A-Z])[ADP]?(GND|VCC|VDD|VSS|VEE|VIN|VOUT|VBAT|VBUS|VSYS)", re.IGNORECASE
)
# How wide supply tracks get where there is room and nothing says what they carry.
SUPPLY_MM = 1.0
ROUNDS = 30
# Tries with wire links from the empty board; more than three hardly save links.
WIRE_TRIES = 3
# Nets cannot cross on one layer, so many short tries find more than a few long ones.
ONE_LAYER_TURNS, ONE_LAYER_PATIENCE, ONE_LAYER_REPAIRS = 6, 5, 20
# Search steps for one board, over all attempts.
WORK = 4_000_000
# Room around the named nets that a partial reroute looks at first.
MARGIN_MM = 15
# No common pour clearance is wider, so copper farther away leaves a fill as it was.
POUR_REACH_MM = 1.0
MAX_CELLS = 400_000
OwnGaps = Mapping[tuple[str, str], float]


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


def _rules(machine: Machine, own_gaps: OwnGaps | None = None) -> list[Rules]:
    """Comfortable sizes first, then sizes nearer the machine's limits for tight boards."""
    tool = machine.tool_diameter or 0
    gap = max(machine.min_gap, tool)
    ring = machine.min_annular if machine.min_via_annular is None else machine.min_via_annular
    edge = max(gap, edge_limit(machine))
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
            own_gaps=own_gaps or {},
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


def _too_close(findings: list[Finding], machine: Machine) -> list[Finding]:
    """Fixed copper that already breaks a limit, which no routing can mend."""
    bad = [f for f in findings if f.rule in SPACING and f.severity == Severity.error]
    if not bad:
        return []
    more = f" There are {len(bad) - 1} more such places." if len(bad) > 1 else ""
    return [
        Finding(
            id="route.hopeless",
            rule="route.hopeless",
            severity=Severity.warning,
            title=f"No routing can make this placement legal on {machine.name}",
            detail=f"{bad[0].title}. {bad[0].detail}{more} Move the parts, or use other footprints "
            "or another machine. The router stopped early.",
            locations=bad[0].locations,
        )
    ]


def _shut_in(net: str, pin: str, rules: Rules, machine: Machine) -> Finding:
    return Finding(
        id=f"route.hopeless-{net}",
        rule="route.hopeless",
        severity=Severity.warning,
        title=f"No track can reach {pin} on net {net}",
        detail=f"With {rules.width:g} mm tracks and {rules.gap:g} mm gaps, the smallest that the "
        f"router uses on {machine.name}, fixed copper and the board edge close every way out, "
        "whatever the other nets do. Move the parts, or use another footprint or machine.",
        locations=[Location(ref=pin.split(".")[0] if "." in pin else None, net=net)],
    )


def _with_wires(
    empty: Design,
    partial: Design,
    missing,
    machine: Machine,
    layer: str,
    area: float,
    seed: int,
    budget: Budget,
    nets: set[str] | None,
    fewest: bool,
    bodies: Sequence[Box],
    own_gaps: OwnGaps,
) -> tuple[Design, list[Part]] | None:
    """A complete board with wire links, or None; `fewest` compares all tries, not just the first.

    The first try keeps the tracks found so far; the others start from the empty board.
    """
    rules = _rules(machine, own_gaps)[-1]
    step = max(0.2, (area / MAX_CELLS) ** 0.5)
    best = None
    tries = [(partial, {m[0] for m in missing})] + [(empty, nets)] * WIRE_TRIES
    for number, (base, names) in enumerate(tries):
        own = Budget(WORK // 4, budget.deadline)
        wired, parts = add_wires(
            base, machine, layer, rules, step, names, f"{seed}/wire{number}", own, bodies
        )
        done, _, findings = verify(wired, machine, nets, verify(base, machine, nets)[2])
        if (
            parts and done and not [f for f in findings if f.severity == Severity.error]
            and (best is None or len(parts) < len(best[1]))
        ):  # fmt: skip
            best = wired, parts
        budget.late = budget.late or own.late
        if budget.late or best and (not fewest or len(best[1]) == 1):
            break
    return best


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
        others = [s for s in new if zone.net is None or s.net != zone.net]
        if close_pairs([area, *others], POUR_REACH_MM, lambda a, b: a.kind == "zone"):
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


def _windows(design: Design, shapes: list[Shape], missing) -> list[Box | None]:
    """Where to route: near the open links first, where a fine grid is affordable, then anywhere."""
    whole = _board_box(design, shapes)
    ends = {(node.ref, node.pin) for _, *link in missing for node in link}
    boxes = np.array([s.box for s in shapes if s.kind == "pad" and (s.ref, s.pin) in ends])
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
    jumpers: bool = False,
    widths: dict[str, float] | None = None,
    bodies: Sequence[Box] = (),
    own_gaps: OwnGaps | None = None,
) -> RouteResult:
    """Route the unconnected nets of a placed board and judge the result from its geometry.

    Copper already on the board is kept exactly as it is. With `nets`, only those nets get new
    copper: `unrouted` and `complete` speak about them alone, and `findings` leaves out faults
    that the board had before. Nets with fewer than two separate pads need nothing.

    Tracks may cross the pour of another net. That pour then loses its saved fill, and a
    `route.refill` finding and a line in `Design.warnings` ask for a new one. A net joined only by
    pours gets tracks when the whole board is routed. With `nets`, the saved fills of those nets
    count as connections; if a `route.refill` finding names one of them, check it again after the
    refill, because new copper of another net may have cut it. The search stops after a fixed
    amount of work, so the same seed gives the same board on any machine. `timeout` is a safety
    stop; when it fires, a `route.timeout` finding says so.

    A `route.hopeless` finding means that no routing can finish this placement on this machine.
    When one copper layer is not enough, a `route.jumpers` finding lists wire links that would
    complete the board. They are added, as parts W1, W2 and so on, only with `jumpers`, which also
    searches longer for a board with fewer of them.

    `widths` names the narrowest track in mm for some nets. They are routed first, with tracks and
    vias of that size, and narrower only on the last 2 mm to a pad that leaves no room. A net that
    finds no such way is routed as any other, and a `route.narrow` finding names it.

    `bodies` are the boxes that parts cover; no wire link ends inside one.

    `own_gaps` gives pads, by part and pin, that ask for more room than the machine does, and nets,
    as `("", net)`, that keep it from all others. Such a net is routed first; if there is no room, it
    is routed as any other, and a `route.close` finding names it.
    """
    if isinstance(nets, str):
        raise TypeError("nets must be a collection of net names, not one string")
    began = time.monotonic()
    nets = None if nets is None else set(nets)
    work = design.model_copy(deep=True)
    if work.board is None:
        finding = _note("route.no_board", "Nothing to route", "The design has no board.")
        return RouteResult(design=work, complete=False, findings=[finding])
    thin: list[Finding] = []
    apart = {net: gap for (ref, net), gap in (own_gaps or {}).items() if not ref}
    if widths or apart:
        work, thin = _lay_wide(work, machine, widths or {}, apart, seed, timeout, nets, jumpers, bodies, own_gaps)
    # The rest of the time goes to cleaning up and checking.
    budget = Budget(WORK, began + 0.9 * timeout)
    board = work.board
    known = [] if nets is None else verify(work, machine, ())[2]
    done, missing, findings = verify(work, machine, nets, known)
    best = (len(missing), 0.0, work, done, missing, findings)
    notes = _too_close(findings, machine) if nets is None and missing else []
    most = WORK // 4 if notes else WORK

    if missing and timeout > 0:
        stack = copper_layers(board)
        layers = _routing_layers(work, machine, stack)
        shapes = board_shapes(work) + drawings(work) + bores(work) + keepouts(board)
        # A full reroute may cut any pour, so only a partial one relies on them.
        planes = [] if nets is None else [s for s in fills(board) if s.net in nets]
        edges = outline_edges(board)
        tied = ties(work)
        supplies = supply_nets(work)
        size = _area(_board_box(work, shapes))
        links = join_close_pads(
            shapes, planes, nets, layers, edges, stack, _rules(machine, own_gaps), tied
        )
        old = len(board.tracks), len(board.vias)

        def judge(tracks: list[Track], vias: list[Via]) -> bool:
            """Keep this board if it beats the best one; true when nothing is missing."""
            nonlocal best
            trial = board.model_copy(
                update={"tracks": board.tracks + links + tracks, "vias": board.vias + vias}
            )
            trial = _drop_faults(work.model_copy(update={"board": trial}), machine, *old)
            filled, refill = _refill(trial, *old)
            done, missing, findings = verify(filled if nets is None else trial, machine, nets, known)
            new = trial.board.tracks[old[0] :]
            size = sum(abs(t.x1 - t.x2) + abs(t.y1 - t.y2) for t in new) + 5 * len(vias)
            # The untouched board ranks last at equal links, so partial copper is kept.
            if best[1] == 0 or (len(missing), size) < best[:2]:
                best = (len(missing), size, filled, done, missing, findings + refill)
            return not missing

        if links:
            start = work.model_copy(
                update={"board": board.model_copy(update={"tracks": board.tracks + links})}
            )
            shapes = board_shapes(start) + drawings(work) + bores(work) + keepouts(board)
        attempts = []
        if not (links and judge([], [])):
            for window in [None] if nets is None else _windows(work, shapes, best[4]):
                listed = list(
                    _attempts(machine, _area(window) if window else size, len(layers), own_gaps)
                )
                finest = min(step for _, step, *_ in listed)
                attempts += [(window, finest, a) for a in (listed[:-2] if window else listed)]
        ids = net_ids(shapes)
        proved: set[float] = set()
        for number, (window, finest, (rules, step, bias, weight)) in enumerate(attempts):
            if number and budget.spent:
                break
            # The search near the open links must leave work to try the whole board.
            budget.cap = most // 2 if window else most
            if budget.used >= budget.cap:
                continue
            plan = Negotiator(
                board, shapes, stack, layers, rules, step,
                random.Random(f"{seed}/{number}"), budget, bias, nets, window, planes, tied,
                weight=weight,
            )  # fmt: skip
            # A finer grid follows, and it may reach pads that this one cannot.
            if step > finest and plan.sealed():
                continue
            if len(layers) == 1:
                jobs = plan.run(ROUNDS, ONE_LAYER_PATIENCE, ONE_LAYER_REPAIRS)
            else:
                jobs = plan.run(ROUNDS)
            wide = {name: max(SUPPLY_MM, 2 * rules.width) for name in supplies} | (widths or {})
            if judge(*lay_copper(plan, jobs, shapes, ids, edges, stack, rules, wide, budget)):
                break
            last_rules = window is None and rules == _rules(machine, own_gaps)[-1]
            if not notes and last_rules and step not in proved and not budget.late:
                proved.add(step)
                shut = plan.walled_in({name for name, _, _ in best[4]})
                if shut:
                    notes += [_shut_in(net, pin, rules, machine) for net, pin in shut]
                    break
        if len(layers) == 1 and best[4] and most == WORK and not budget.late:
            wired = _with_wires(
                work, best[2], best[4], machine, layers[0], size, seed, budget, nets, jumpers, bodies,
                own_gaps or {},
            )
            if wired:
                offer = describe(*wired, added=jumpers)
                notes = [offer] if jumpers else [*notes, offer]
                if jumpers:
                    done, missing, findings = verify(wired[0], machine, nets, known)
                    best = (len(missing), 0.0, wired[0], done, missing, findings)
    _, _, result, done, missing, findings = best
    findings = findings + notes + thin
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


def _lay_wide(
    design: Design, machine: Machine, widths: dict[str, float], apart: dict[str, float], seed: int,
    timeout: float, nets: set[str] | None, jumpers: bool, bodies: Sequence[Box],
    own_gaps: OwnGaps | None,
) -> tuple[Design, list[Finding]]:  # fmt: skip
    """The board with the nets in `apart` and `widths` routed, and a note for each that failed."""
    notes = []
    todo = [(apart.get(n, 0), widths.get(n, 0), n) for n in widths.keys() | apart.keys()]
    for gap, width, name in sorted(todo, key=lambda t: (-t[0], -t[1], t[2])):
        if nets is not None and name not in nets:
            continue
        layers = _routing_layers(design, machine, copper_layers(design.board))
        rules = _rules(machine, own_gaps)
        if gap > machine.min_gap:
            size = max(width, rules[0].width)
            far = wide_machine(machine, round(width, 4)) if width > machine.min_track else machine
            far = far.model_copy(update={"min_gap": gap})
            start = add_necks(design, name, size + 2 * (gap - rules[0].gap), rules, layers)
            done = route(start, far, seed=seed, timeout=timeout / 2, nets=[name], jumpers=jumpers,
                         bodies=bodies, own_gaps=own_gaps)  # fmt: skip
            if done.complete:
                design = done.design
                continue
            notes.append(_no_room(
                "route.close", name, f"No room for a gap of {gap:g} mm around {name}",
                f"{name} was asked to stay {gap:g} mm away from all other copper. The router "
                "found no way for that, so it kept the gap that every net gets.",
            ))  # fmt: skip
        if width <= machine.min_track:
            continue
        wide = wide_machine(machine, round(width, 4))
        near = {k: v for k, v in (own_gaps or {}).items() if k != ("", name)}
        start = add_necks(design, name, wide.min_track, rules, layers)
        done = route(start, wide, seed=seed, timeout=timeout / 2, nets=[name], jumpers=jumpers,
                     bodies=bodies, own_gaps=near)  # fmt: skip
        if done.complete:
            design = done.design
            continue
        notes.append(_no_room(
            "route.narrow", name, f"No room for {width:.2f} mm tracks on {name}",
            f"{name} was asked to have tracks of {width:.2f} mm or more. The router "
            "found no way for them, so it used what fits.",
        ))  # fmt: skip
    return design, notes


def _no_room(rule: str, net: str, title: str, detail: str) -> Finding:
    return Finding(id=f"{rule}-{net}", rule=rule, severity=Severity.warning, title=title, detail=detail,
                   locations=[Location(net=net)])  # fmt: skip


def _attempts(machine: Machine, area: float, layers: int, own_gaps: OwnGaps | None = None):
    """Sizes, grid step, layer bias and search weight of each try, in order."""
    finest = max(0.1, (area / MAX_CELLS) ** 0.5)
    rules = _rules(machine, own_gaps)
    if layers == 1:
        coarse = max(0.2, finest)
        for sizes in rules[:-1]:
            yield sizes, coarse, 1.0, WEIGHT
        # Each try has its own net order; the work limit ends this before the list does.
        for _ in range(ONE_LAYER_TURNS):
            yield rules[-1], coarse, 1.0, WEIGHT
            yield rules[-1], coarse, 1.0, 1.0
            if finest < coarse:
                yield rules[-1], finest, 1.0, WEIGHT
        return
    for sizes in rules:
        if finest < 0.2:
            yield sizes, 0.2, 1.2, WEIGHT
        yield sizes, finest, 1.2, WEIGHT
    yield rules[-1], finest, 1.0, WEIGHT
    yield rules[-1], finest, 1.5, WEIGHT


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
