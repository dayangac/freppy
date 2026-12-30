from __future__ import annotations

import math
from collections.abc import Collection

import numpy as np

from ..checks.circuit import Circuit
from ..checks.contacts import contact_nets
from ..checks.names import is_ground, supply
from ..machine.current import drill_for
from ..models import Design, Machine, Track, Via, Zone
from .ampacity import NECK_MM, inner_width, is_light
from .copper import INNER, planes_of
from .errors import finding
from .plan import Plan
from .pour import Box, Ground, inset
from .raster import FAR, SPOKE, STEP, cut_out, pieces_of

STACK = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
WIDTH = 0.3
# How far a pad's via may be, and how near an earlier one may be shared.
REACH, SHARE = 4.0, 1.5


def plane_nets(plan: Plan) -> list[str]:
    """The nets of the inner layers: ground, then the main supply or ground again."""
    size = {n: len(pins) for n, pins in plan.nets.items()}
    grounds = sorted((n for n in size if is_ground(n)), key=lambda n: (-size[n], n))
    rails = sorted(
        (n for n in size if not is_ground(n) and (n in plan.currents or supply(n)[1])),
        key=lambda n: (-size[n], n),
    )
    if not grounds:
        return []
    return [grounds[0], (rails or grounds)[0]]


class _Fields:
    """Distances to the copper of other nets on both outer layers, kept up to date."""

    def __init__(self, ground: Ground, nets: list[str]) -> None:
        self.ground, self.grid = ground, ground.grid
        self.clear = max(ground.clear, 0.25)
        self.field = {
            (net, name): ground.distance(name, net, same=False) for net in nets for name in ("F.Cu", "B.Cu")
        }
        self.own = {net: self.grid.far() for net in nets}
        for net, field in self.own.items():
            for shape in ground.pads(net):
                self.grid.draw(field, shape, ground.reach)

    def add(self, net: str, x0: float, y0: float, x1: float, y1: float, r: float, layers) -> None:
        xs, ys = np.meshgrid(self.grid.xs, self.grid.ys)
        dx, dy = x1 - x0, y1 - y0
        size = dx * dx + dy * dy
        t = np.clip(((xs - x0) * dx + (ys - y0) * dy) / size, 0, 1) if size else 0.0
        gap = np.hypot(xs - x0 - t * dx, ys - y0 - t * dy) - r
        for (other, name), field in self.field.items():
            if other != net and name in layers:
                np.minimum(field, gap, out=field)

    def room(self, net: str, layer: str, a, b) -> float:
        """The least distance to other nets along a line."""
        n = max(2, math.ceil(math.dist(a, b) / STEP) + 1)
        found = []
        for t in np.linspace(0, 1, n):
            cell = self.grid.cell(a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            found.append(self.field[net, layer][cell] if cell else -1.0)
        return min(found)


def add_planes(
    plan: Plan, placed: Design, machine: Machine, widths: dict[str, float]
) -> tuple[Design, set[str]]:
    """A placed four-layer board with inner planes and a via at each surface pad that needs one.

    Returns also the nets that the planes join completely, so that no track has to.
    """
    nets = plane_nets(plan)
    board = placed.board.model_copy(update={"layers": STACK})
    placed = placed.model_copy(update={"board": board})
    frame = inset(board, machine)
    if not nets or frame is None:
        return placed, set()
    ground = Ground(placed, machine, frame, ["F.Cu", "B.Cu"])
    # Vias for a strong current are larger, so other copper counts from further away.
    ground.reach += drill_for(max(widths.values(), default=0), machine.copper_um) / 2
    fields = _Fields(ground, list(dict.fromkeys(nets)))
    vias: list[Via] = []
    tracks: list[Track] = []
    done = set(nets)
    for net in dict.fromkeys(nets):
        need_mm = widths.get(net, 0)
        drill = max(ground.drill, math.ceil(drill_for(need_mm, machine.copper_um) * 20) / 20)
        size = round(ground.via + drill - ground.drill, 3)
        half = size / 2
        for index, pad in enumerate(board.pads):
            if pad.net != net or pad.drill or not any(n.endswith(".Cu") for n in pad.layers):
                continue
            layer = "F.Cu" if "F.Cu" in pad.layers else "B.Cu"
            shape = next(s for s in ground.pads(net) if s.index == index)
            at = shape.at
            light = is_light(plan, net, pad.ref, pad.number)
            target = max(WIDTH, 0 if light else need_mm)
            wide = round(max(machine.min_track, min(target, pad.width, pad.height)), 3)
            clear = fields.clear + ground.extra(net)
            need = wide / 2 + clear
            thin = not light and wide < need_mm
            reach = min(REACH, NECK_MM + min(pad.width, pad.height) / 2) if thin else REACH
            near = [
                v for v in vias
                if v.net == net
                and math.dist(at, (v.x, v.y)) <= min(reach, SHARE + max(pad.width, pad.height) / 2)
                and fields.room(net, layer, at, (v.x, v.y)) >= need
            ]  # fmt: skip
            spot = (near[0].x, near[0].y) if near else _spot(
                fields, net, layer, at, half, need, vias, reach
            )
            if spot is None:
                done.discard(net)
                continue
            if not near:
                vias.append(Via(net=net, x=spot[0], y=spot[1], size=size, drill=drill,
                                layers=["F.Cu", "B.Cu"]))  # fmt: skip
                fields.add(net, *spot, *spot, half, ("F.Cu", "B.Cu"))
            tracks.append(
                Track(net=net, x1=at[0], y1=at[1], x2=spot[0], y2=spot[1], width=wide, layer=layer)
            )
            fields.add(net, *at, *spot, wide / 2, (layer,))
    loop = [(float(x), float(y)) for x, y in board.outline[0]]
    # The solid fill only tells the router what the planes join; KiCad fills them properly later.
    zones = [
        Zone(
            net=net,
            layers=[layer],
            polygon=loop,
            filled={layer: [loop]},
            solid=net in widths and inner_width(widths[net], machine) > 4 * SPOKE,
        )
        for net, layer in zip(nets, INNER, strict=True)
    ]
    changed = {
        "zones": [*board.zones, *zones], "vias": [*board.vias, *vias],
        "tracks": [*board.tracks, *tracks],
    }  # fmt: skip
    return placed.model_copy(update={"board": board.model_copy(update=changed)}), done


def _spot(fields: _Fields, net: str, layer: str, at, half: float, need: float, vias: list[Via],
          reach: float = REACH):  # fmt: skip
    """The nearest place for a via that a straight track reaches."""
    ground, grid = fields.ground, fields.grid
    i0, i1 = np.searchsorted(grid.xs, (at[0] - reach, at[0] + reach))
    j0, j1 = np.searchsorted(grid.ys, (at[1] - reach, at[1] + reach))
    x, y = np.meshgrid(grid.xs[i0:i1], grid.ys[j0:j1])
    part = np.s_[j0:j1, i0:i1]
    good = (
        (np.minimum(fields.field[net, "F.Cu"], fields.field[net, "B.Cu"])[part]
         >= half + fields.clear + ground.extra(net) + STEP)
        & (ground.rim[part] >= half + STEP) & (fields.own[net][part] >= half + 0.1)
    )  # fmt: skip
    for v in vias:
        good &= np.hypot(x - v.x, y - v.y) >= v.size + 0.2
    away = np.where(good, np.hypot(x - at[0], y - at[1]), FAR * 9)
    for k in np.argsort(away, axis=None)[:400]:
        j, i = np.unravel_index(k, away.shape)
        if away[j, i] > reach:
            return None
        spot = (round(float(x[j, i]), 3), round(float(y[j, i]), 3))
        if fields.room(net, layer, at, spot) >= need:
            return spot
    return None


def bare(design: Design) -> Design:
    """The board with its planes unfilled."""
    zones = [z.model_copy(update={"filled": {}}) for z in design.board.zones]
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})


def set_planes(design: Design, machine: Machine | None = None, whole: Collection[str] = ()) -> Design:
    """The board with its planes reaching to its present edge, unfilled.

    With a machine they also stay away from switched contacts, but for the nets in `whole`.
    """
    loop = [(float(x), float(y)) for x, y in design.board.outline[0]]
    cuts = _cuts(design, machine) if machine else {}
    zones, seen = [], set()
    for z in bare(design).board.zones:
        if not set(z.layers) <= set(INNER):
            zones.append(z)
            continue
        key = (z.net, tuple(z.layers))
        if key in seen:
            continue
        seen.add(key)
        holes = [c for name in z.layers for c in cuts.get((name, z.net), []) if z.net not in whole]
        (xs, ys) = zip(*loop, strict=True)
        loops = cut_out((min(xs), min(ys), max(xs), max(ys)), holes) if holes else [loop]
        zones += [z.model_copy(update={"polygon": x}) for x in loops]
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})


def _cuts(design: Design, machine: Machine) -> dict[tuple[str, str], list[Box]]:
    """What each plane leaves out around switched contacts, unless that would cut it into pieces."""
    board, frame = design.board, inset(design.board, machine)
    if frame is None or not contact_nets(Circuit(design, {})) or len(board.outline) != 1:
        return {}
    ground = Ground(design, machine, frame, list(INNER))
    cuts = {}
    for net, layers in planes_of(board).items():
        spots = [s.at for s in ground.shapes if s.net == net and s.kind in ("via", "pad")]
        for layer in layers:
            # Where the plane's own pin or via stands that near, the plane has to reach it.
            cuts[layer, net] = [
                b for b in ground.boxes(layer, net)
                if not any(b[0] < x < b[2] and b[1] < y < b[3] for x, y in spots)
            ]  # fmt: skip
    split = {x.net for f in split_planes(design, machine, cuts) for x in f.locations}
    return {(layer, net): boxes for (layer, net), boxes in cuts.items() if net not in split}


def split_planes(design: Design, machine: Machine, cuts: dict[tuple[str, str], list[Box]] | None = None) -> list:
    """Planes that holes of other nets cut into pieces, so that they do not join their net."""
    planes, frame = planes_of(design.board), inset(design.board, machine)
    if not planes or frame is None:
        return []
    ground = Ground(design, machine, frame, list(INNER))
    found = []
    for net, layers in sorted(planes.items()):
        spots = [
            s.at for s in ground.shapes
            if s.net == net and (s.kind == "via" or s.kind == "pad" and design.board.pads[s.index].drill)
        ]  # fmt: skip
        whole = False
        for layer in layers:
            free = (ground.distance(layer, net, same=False) >= ground.clear + 0.1) & (ground.rim >= 0.1)
            for box in (cuts or {}).get((layer, net), ()):
                free &= ~ground.inside(box)
            pieces = pieces_of(free)
            ids = {int(pieces[c]) if (c := ground.grid.cell(*at)) else 0 for at in spots}
            whole |= len(ids) < 2 and 0 not in ids
        if not whole:
            found.append(
                finding(
                    "author.plane-split", f"The plane on {net} is cut into pieces",
                    "Holes of other nets stand too close together, so it does not join all its pins.",
                    key=net, locations=[{"net": net}],
                )
            )  # fmt: skip
    return found

