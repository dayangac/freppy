from __future__ import annotations

import itertools
import math
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from ..machine.shapes import board_shapes, bores, drawings, keepouts, outline_edges, ties
from ..models import (
    Design,
    Finding,
    Location,
    Machine,
    Node,
    Pad,
    Part,
    Pin,
    Placement,
    Severity,
    Track,
    Via,
)
from .cleanup import lay_copper
from .negotiate import Box, Negotiator, Rules, net_ids
from .search import Budget

WIRE = "wire"
# Hole and ring for a hand-soldered wire.
HOLE_MM, RING_MM = 0.8, 0.4
# A landing costs as much as this length of track, so wires stay few.
LANDING_MM = 10.0


def _landing(rules: Rules, machine: Machine) -> Rules:
    drill = max(HOLE_MM, machine.min_drill)
    ring = max(RING_MM, machine.min_annular or 0, rules.hole_gap - rules.gap)
    return replace(rules, via_size=round(drill + 2 * ring, 4), via_drill=drill)


def _wires(tracks: list[Track], vias: list[Via]) -> list[tuple[Via, Via]]:
    """The landings that each run of wire joins; the wire itself goes straight."""
    at = {(v.net, v.x, v.y): v for v in vias}
    parent: dict[tuple, tuple] = {}

    def find(p: tuple) -> tuple:
        while parent.setdefault(p, p) != p:
            p = parent[p]
        return p

    for t in tracks:
        parent[find((t.net, t.x1, t.y1))] = find((t.net, t.x2, t.y2))
    runs = defaultdict(list)
    for key, via in at.items():
        if key in parent:
            runs[find(key)].append(via)
    wires = []
    for ends in runs.values():
        done, left = ends[:1], ends[1:]
        while left:
            a, b = min(
                itertools.product(done, left),
                key=lambda p: math.dist((p[0].x, p[0].y), (p[1].x, p[1].y)),
            )
            wires.append((a, b))
            done.append(b)
            left.remove(b)
    return wires


def add_wires(
    design: Design,
    machine: Machine,
    layer: str,
    rules: Rules,
    step: float,
    nets: set[str] | None,
    seed: str,
    budget: Budget,
    bodies: Sequence[Box] = (),
) -> tuple[Design, list[Part]]:
    """Route `nets` on one copper layer with wire links, each added as a part with two pads.

    No link ends inside one of the `bodies`, because a part covers the board there.
    """
    board = design.board
    rules = _landing(rules, machine)
    others = sorted({"F.Cu", "B.Cu"} - {layer})
    stack = [layer, *others, WIRE]
    shapes = board_shapes(design) + drawings(design) + bores(design) + keepouts(board)
    ids = net_ids(shapes)
    edges = outline_edges(board)
    plan = Negotiator(
        board, shapes, stack, [layer, WIRE], rules, step, random.Random(seed), budget,
        nets=nets, ties=ties(design), via_mm=LANDING_MM, joints=1,
    )  # fmt: skip
    x, y = np.meshgrid(plan.grid.xs, plan.grid.ys)
    half = rules.via_size / 2
    for x0, y0, x1, y1 in bodies:
        over = (x > x0 - half) & (x < x1 + half) & (y > y0 - half) & (y < y1 + half)
        plan.via_room = plan.via_room & ~over
    jobs = plan.run(20)
    tracks, vias = lay_copper(plan, jobs, shapes, ids, edges, stack, rules, {}, budget)
    refs = {p.ref for p in design.parts} | {p.ref for p in board.pads}
    names = (f"W{i}" for i in itertools.count(1) if f"W{i}" not in refs)
    parts, pads, nodes = [], [], defaultdict(list)
    for a, b in _wires([t for t in tracks if t.layer == WIRE], vias):
        ref = next(names)
        for number, end in (("1", a), ("2", b)):
            pads.append(
                Pad(ref=ref, number=number, net=a.net, x=end.x, y=end.y, width=end.size,
                    height=end.size, shape="circle", layers=[layer], drill=end.drill)
            )  # fmt: skip
            nodes[a.net].append(Node(ref=ref, pin=number))
        parts.append(
            Part(
                ref=ref,
                value="wire link",
                pins=[Pin(number=n, net=a.net) for n in "12"],
                joined=[["1", "2"]],
                placement=Placement(x=(a.x + b.x) / 2, y=(a.y + b.y) / 2),
            )
        )
    copper = [t for t in tracks if t.layer == layer]
    return design.model_copy(
        update={
            "parts": design.parts + parts,
            "nets": [
                n.model_copy(update={"nodes": n.nodes + nodes[n.name]}) if n.name in nodes else n
                for n in design.nets
            ],
            "board": board.model_copy(
                update={"tracks": board.tracks + copper, "pads": board.pads + pads}
            ),
        }
    ), parts


def describe(design: Design, wires: list[Part], added: bool) -> Finding:
    ends = [
        [next(p for p in design.board.pads if p.ref == w.ref and p.number == n) for n in "12"]
        for w in wires
    ]
    many = f"{len(wires)} wire link{'s' if len(wires) > 1 else ''}"
    listed = "; ".join(
        f"{a.net} from ({a.x:.2f}, {a.y:.2f}) to ({b.x:.2f}, {b.y:.2f}), "
        f"{math.dist((a.x, a.y), (b.x, b.y)):.1f} mm"
        for a, b in ends
    )
    return Finding(
        id="route.jumpers",
        rule="route.jumpers",
        severity=Severity.info,
        title=f"{many} complete{'' if len(wires) > 1 else 's'} this board"
        if added
        else f"{many} would complete this board",
        detail="On one copper layer these nets cannot all be joined by tracks. Solder an insulated "
        f"wire, or a 0-ohm resistor where it reaches: {listed}."
        + ("" if added else " Nothing was added; route again with jumpers=True to add them."),
        locations=[Location(net=p.net, x=p.x, y=p.y) for pair in ends for p in pair],
    )
