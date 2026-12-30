from __future__ import annotations

from dataclasses import replace

import numpy as np

from ..checks.circuit import Circuit
from ..checks.contacts import contact_nets
from ..checks.names import is_ground
from ..checks.spacing import class_gaps, net_gaps
from ..machine.shapes import Shape, board_shapes
from ..models import Board, Design, Machine, Via, Zone
from .edge import inwards
from .gaps import CONTACT_GAPS
from .plan import Plan
from .raster import FAR, RELIEF, STEP, THIN, Grid, cut_out, pieces_of, ring, spokes
from .tabs import Tab, find_tabs, grow, joined_area
from .toolkit import edge_room, gap_limit

MAX_CELLS = 4_000_000
# What the exporter writes into a zone as its clearance.
CLEAR = 0.2
# From a pad's edge to where its thermal spokes end.
SPOKES = RELIEF + 2 * THIN
HOLE, RIM, HOLE_ROOM = 0.3, 0.15, 0.25
AREA_PER_VIA = 100.0
MAX_VIAS = 12
Box = tuple[float, float, float, float]


def copper_room(machine: Machine) -> float:
    return edge_room(machine)


def inset(board: Board, machine: Machine) -> Box | None:
    """The box that copper areas may use, or None if it is too small or too large to work on."""
    (xs, ys), room = zip(*board.outline[0], strict=True), copper_room(machine)
    x0, y0, x1, y1 = min(xs) + room, min(ys) + room, max(xs) - room, max(ys) - room
    if min(x1 - x0, y1 - y0) < 1 or (x1 - x0) * (y1 - y0) / STEP**2 > MAX_CELLS:
        return None
    return x0, y0, x1, y1


def _side(board: Board) -> str:
    """The copper side of a board with one layer."""
    layers = [t.layer for t in board.tracks]
    return max(("F.Cu", "B.Cu"), key=layers.count)


class Ground:
    """The routed copper as distances on a grid, and the areas laid out on it so far."""

    def __init__(self, design: Design, machine: Machine, frame: Box, layers: list[str]) -> None:
        self.design, self.frame, self.layers = design, frame, layers
        self.clear = max(CLEAR, gap_limit(machine))
        self.drill = max(machine.min_drill, HOLE)
        ring_width = machine.min_via_annular
        ring_width = machine.min_annular if ring_width is None else ring_width
        self.via = round(self.drill + 2 * max(ring_width or 0, RIM), 3)
        self.reach = self.via / 2 + max(self.clear, HOLE_ROOM) + 0.3
        self.shapes = board_shapes(design)
        self.gaps = class_gaps(design)
        self.room = net_gaps(design)
        for net in set().union(*contact_nets(Circuit(design, {})).values()):
            self.room[net] = max(self.room.get(net, 0), CONTACT_GAPS[0])
        self.grid = Grid(*frame)
        x, y = np.meshgrid(self.grid.xs, self.grid.ys)
        self.rim = inwards(x, y, design.board.outline[0]) - copper_room(machine)
        self.cuts: dict[str, list[Box]] = {name: [] for name in layers}

    def distance(self, layer: str, net: str, same: bool) -> np.ndarray:
        """Distance to the copper on this net, or to all copper that is not."""
        field = self.grid.far()
        for shape in self.shapes:
            if layer in shape.layers and (shape.net == net) == same:
                more = 0 if same else max(self.extra(shape.net), self.extra(net))
                self.grid.draw(field, replace(shape, radius=shape.radius + more) if more else shape, self.reach)
        return field

    def extra(self, net: str | None) -> float:
        """The room beyond `clear` that the voltage of a net asks for."""
        return max(0.0, self.gaps.get(net, 0) - self.clear)

    def keep_off(self, net: str) -> None:
        """Cut out the room that no net class asks KiCad for."""
        for layer, cuts in self.cuts.items():
            cuts += self.boxes(layer, net)

    def boxes(self, layer: str, net: str, ref: str | None = None) -> list[Box]:
        """The room around copper on this layer that an area on `net` has to leave; `ref` is its own part."""
        found = []
        for shape in self.shapes:
            if layer not in shape.layers or shape.net == net or shape.kind == "hole" or ref and shape.ref == ref:
                continue
            near = [n for n in (net, shape.net) if self.room.get(n, 0) > max(self.gaps.get(n, 0), self.clear)]
            if near:
                gap = max(self.room[n] for n in near)
                x0, y0, x1, y1 = shape.box
                found.append((x0 - gap, y0 - gap, x1 + gap, y1 + gap))
        return found

    def pads(self, net: str) -> list[Shape]:
        return [s for s in self.shapes if s.kind == "pad" and s.net == net]

    def turns(self, shape: Shape) -> tuple[float, ...]:
        """The directions KiCad may give the thermal spokes of a pad."""
        pad = self.design.board.pads[shape.index]
        return (0.0, 45.0) if pad.shape == "circle" else (pad.rotation,)

    def free(self, layer: str, net: str, solid: bool = False) -> np.ndarray:
        """Where KiCad can fill an area of this net."""
        relief = self.grid.far()
        for shape in () if solid else self.pads(net):
            if layer in shape.layers:
                self.grid.draw(relief, shape, RELIEF + THIN)
        free = (
            (self.distance(layer, net, same=False) >= self.clear + THIN / 2)
            & (self.rim >= THIN / 2) & (relief >= RELIEF + THIN / 2)
        )  # fmt: skip
        for box in self.cuts[layer]:
            free &= ~self.inside(box)
        return free

    def inside(self, box: Box) -> np.ndarray:
        x0, y0, x1, y1 = box
        across = (self.grid.xs > x0) & (self.grid.xs < x1)
        return np.outer((self.grid.ys > y0) & (self.grid.ys < y1), across)

    def holds(self, layer: str, net: str, pieces: np.ndarray, vias: list) -> bool:
        """Whether every pad of the net on this layer gets two spokes and company, or none."""
        held: dict[int, set] = {}
        for x, y in vias:
            held.setdefault(int(pieces[self.grid.cell(x, y)]), set()).add((x, y))
        for shape in self.shapes:
            spot = self.grid.cell(*shape.at)
            if spot and shape.net == net and shape.kind != "pad" and layer in shape.layers:
                held.setdefault(int(pieces[spot]), set()).add((shape.kind, shape.index))
        reached = [
            (s, spokes(self.grid, pieces, s, t))
            for s in self.pads(net) if layer in s.layers for t in self.turns(s)
        ]  # fmt: skip
        for shape, found in reached:
            for n in found:
                held.setdefault(n, set()).add(("pad", shape.index))
        starved = any(
            len(found) == 1 or any(len(held[n]) < 2 for n in found) for _, found in reached
        )
        return bool(held) and not starved

    def tab_pads(self, tab: Tab, layer: str) -> list[Shape]:
        """The pads of the tab's pin on this layer."""
        return [
            s for s in self.pads(tab.net) if s.ref == tab.ref and s.pin == tab.pin and layer in s.layers
        ]


def pour(plan: Plan, design: Design, machine: Machine) -> tuple[Design, list[Tab]]:
    """The board with unfilled copper areas, and what each tab gets.

    First a solid area on the net of each heat tab, then ground in the rest, with vias that join
    the two sides. Every pin already has a track, so all of it is extra copper. Ground is left out
    where a pad would hang on a single thermal spoke or on copper joined to nothing else.
    """
    board, tabs = design.board, find_tabs(plan)
    grounds = [n for n in plan.nets if is_ground(n)]
    wanted = plan.pours == "wanted" or (machine.kind == "fab" and plan.pours == "unstated")
    ground = max(grounds, key=lambda n: len(plan.nets[n])) if grounds and wanted else None
    if plan.pours == "not wanted" or not (tabs or ground) or len(board.outline) != 1:
        return design, tabs
    frame = inset(board, machine)
    if frame is None:
        return design, tabs
    two = machine.max_layers > 1 and machine.plated_holes
    state = Ground(design, machine, frame, ["F.Cu", "B.Cu"] if two else [_side(board)])
    zones = [z for t in tabs if t.net != ground for z in _tab_area(state, t, ground)]
    vias: list[Via] = []
    if ground:
        more, vias = _ground(state, ground, [t for t in tabs if t.net == ground])
        zones += more
    if not zones:
        return design, tabs
    changed = {"zones": [*board.zones, *zones], "vias": [*board.vias, *vias]}
    return design.model_copy(update={"board": board.model_copy(update=changed)}), tabs


def _tab_area(state: Ground, tab: Tab, ground: str | None) -> list[Zone]:
    for layer in state.layers:
        pads = state.tab_pads(tab, layer)
        if not pads:
            continue
        free = state.free(layer, tab.net, solid=True)
        for x in state.boxes(layer, tab.net, tab.ref):
            free &= ~state.inside(x)
        crowded = state.grid.far()
        for shape in state.pads(ground) if ground else ():
            if layer in shape.layers:
                state.grid.draw(crowded, shape, SPOKES + state.clear)
        crowded = crowded < SPOKES + state.clear
        (j0, j1, i0, i1), have = grow(state.grid, free, pads, tab.wanted, crowded)
        if have < tab.pad + 1:
            return []
        tab.copper = round(have, 1)
        grid = state.grid
        box = [float(v) for v in (grid.xs[i0], grid.ys[j0], grid.xs[i1 - 1], grid.ys[j1 - 1])]
        box = [round(v, 3) for v in box]
        gap = max(state.clear + state.extra(tab.net), state.room.get(tab.net, 0))
        state.cuts[layer].append((box[0] - gap, box[1] - gap, box[2] + gap, box[3] + gap))
        return [Zone(net=tab.net, layers=[layer], polygon=ring(*box), solid=True)]
    return []


def _ground(state: Ground, net: str, tabs: list[Tab]) -> tuple[list[Zone], list[Via]]:
    grid, layers = state.grid, state.layers
    state.keep_off(net)
    free = {name: state.free(name, net) for name in layers}
    pieces = {name: pieces_of(free[name]) for name in layers}
    spots: list[tuple[float, float]] = []
    x0, y0, x1, y1 = state.frame
    if len(layers) == 2:
        around = max(state.clear, HOLE_ROOM + state.drill / 2 - state.via / 2)
        safe = np.minimum.reduce(
            [state.distance(n, net, same=False) - around for n in layers]
            + [state.distance(n, net, same=True) - HOLE_ROOM for n in layers] + [state.rim]
        ) >= state.via / 2 + STEP  # fmt: skip
        for box in (b for name in layers for b in state.boxes(name, net)):
            safe &= ~state.inside(tuple(v + s * state.via / 2 for v, s in zip(box, (-1, -1, 1, 1), strict=True)))
        spots = _stitch(grid, safe & free["F.Cu"] & free["B.Cu"], pieces, (x1 - x0) * (y1 - y0))
    good = [name for name in layers if state.holds(name, net, pieces[name], spots)]
    if len(good) < 2:
        # Without the other layer's area the vias join nothing.
        spots = []
        good = [name for name in good if state.holds(name, net, pieces[name], spots)]
    for tab in tabs:
        for name in layers:
            if name in good and (pads := state.tab_pads(tab, name)):
                turned = [(s, state.turns(s)[0]) for s in pads]
                tab.copper = round(tab.pad + joined_area(grid, pieces[name], turned), 1)
    zones = []
    if good and not any(state.cuts[name] for name in good):
        zones = [Zone(net=net, layers=good, polygon=ring(*state.frame))]
    else:
        zones = [
            Zone(net=net, layers=[name], polygon=loop)
            for name in good for loop in cut_out(state.frame, state.cuts[name])
        ]  # fmt: skip
    vias = [
        Via(net=net, x=x, y=y, size=state.via, drill=state.drill, layers=["F.Cu", "B.Cu"])
        for x, y in spots
    ]
    return zones, vias


def _stitch(grid: Grid, safe, pieces: dict, area: float) -> list[tuple[float, float]]:
    """Spots for vias that join the two ground areas, spread out, first where a piece has none."""
    rows, cols = np.nonzero(safe)
    if not len(rows):
        return []
    x, y = grid.xs[cols], grid.ys[rows]
    pair = np.stack([p[rows, cols] for p in pieces.values()])
    want = min(MAX_VIAS, max(2, round(area / AREA_PER_VIA)))
    far = np.full(len(rows), FAR * 100)
    chosen: list[tuple[float, float]] = []
    lonely = {(k, int(n)) for k, row in enumerate(pair) for n in np.unique(row)}
    while len(chosen) < want or lonely:
        fresh = np.zeros(len(rows), bool)
        for k, n in lonely:
            fresh |= pair[k] == n
        rank = np.where(fresh if lonely else True, far, -1)
        best = int(rank.argmax())
        if rank[best] < 1 or len(chosen) >= 4 * MAX_VIAS:
            break
        lonely -= {(k, int(pair[k, best])) for k in range(len(pair))}
        spot = (round(float(x[best]), 3), round(float(y[best]), 3))
        chosen.append(spot)
        far = np.minimum(far, np.hypot(x - spot[0], y - spot[1]))
    return chosen
