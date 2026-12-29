from __future__ import annotations

import math

import numpy as np

from ..machine.current import drill_for
from ..machine.shapes import (
    Shape,
    board_shapes,
    bores,
    copper_layers,
    drawings,
    keepouts,
    outline_edges,
)
from ..models import Design, Machine, Track
from .cleanup import Copper, _nearest, _sides
from .field import shape_distance
from .negotiate import Rules, net_ids

# The longest narrow piece between a small pad and a track of full width.
NECK_MM = 2.0
TURNS = 16


def wide_machine(machine: Machine, width: float) -> Machine:
    """The same machine, asked for no track or via that carries less than this width."""
    drill = max(machine.min_drill, math.ceil(drill_for(width, machine.copper_um) * 20) / 20)
    return machine.model_copy(update={"min_track": width, "min_drill": drill})


def add_necks(design: Design, net: str, width: float, rules: list[Rules], layers: list[str]) -> Design:
    """Short tracks out of the pads of this net that a track of `width` cannot reach."""
    board = design.board
    stack = copper_layers(board)
    shapes = board_shapes(design) + drawings(design) + bores(design) + keepouts(board)
    ids = net_ids(shapes)
    copper = Copper.of(shapes, ids, outline_edges(board), stack, rules[-1])
    own_pads = [s for s in shapes if s.kind == "pad" and s.net == net]
    tracks = []
    for shape, own in zip(shapes, ids, strict=True):
        side = next((n for n in layers if n in shape.layers), None)
        if shape.kind != "pad" or shape.net != net or side is None:
            continue
        on = stack.index(side)
        if copper.room(shape.at, shape.at, on, own) >= width / 2 + rules[0].gap + 0.1:
            continue
        # Library footprints may ask for more than the machine's gap, so the wide gap goes first.
        others = [s for s in own_pads if s is not shape and side in s.layers]
        tries = (_neck(copper, shape, own, on, width, r.gap, others) for r in rules)
        found = next((n for n in tries if n), None)
        if found is None:
            continue
        end, thin = found
        a = tuple(round(v, 4) for v in shape.at)
        tracks.append(
            Track(net=net, x1=a[0], y1=a[1], x2=end[0], y2=end[1], width=thin, layer=side)
        )
        copper.add((*a, *end), thin / 2, own, [on])
    changed = {"tracks": [*board.tracks, *tracks]}
    return design.model_copy(update={"board": board.model_copy(update=changed)})


def _neck(
    copper: Copper, shape: Shape, own: int, on: int, width: float, gap: float, others: list[Shape]
):
    """The nearest point where a track of full width can begin, and the width up to it.

    A point on another pad of the net comes first, because it needs no way around the part.
    """
    thin = math.floor(min(width, *_sides(shape)) * 1000) / 1000
    x, y = shape.at
    reach = NECK_MM + math.dist(shape.box[:2], shape.box[2:]) / 2
    # A little spare room lets the grid of the router start here.
    spare = 0.08
    first = None
    for step in range(2, int(reach / 0.1) + 1):
        for k in range(TURNS):
            a = 2 * math.pi * k / TURNS
            end = round(x + 0.1 * step * math.cos(a), 4), round(y + 0.1 * step * math.sin(a), 4)
            if math.dist(end, _nearest(end, shape)) - shape.radius > NECK_MM - 0.1:
                continue
            if copper.room(end, end, on, own) < width / 2 + gap + spare:
                continue
            if copper.room(shape.at, end, on, own) >= thin / 2 + gap - 1e-6:
                at = np.array([end[0]]), np.array([end[1]])
                if any(shape_distance(s, *at).item() <= 0 for s in others):
                    return end, thin
                first = first or (end, thin)
    return first
