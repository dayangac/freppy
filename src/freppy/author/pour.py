from __future__ import annotations

import math

import numpy as np

from ..checks.names import is_ground
from ..machine.shapes import Shape, board_shapes, edges_of
from ..models import Design, Machine, Via, Zone
from .plan import Plan
from .toolkit import edge_room, gap_limit

STEP = 0.1
MAX_CELLS = 4_000_000
# What the exporter writes into a zone: clearance, thinnest copper, thermal gap and spoke width.
CLEAR, THIN, RELIEF, SPOKE = 0.2, 0.2, 0.3, 0.3
HOLE, RIM, HOLE_ROOM = 0.3, 0.15, 0.25
AREA_PER_VIA = 100.0
MAX_VIAS = 12
FAR = 9.0


class _Grid:
    def __init__(self, x0: float, y0: float, x1: float, y1: float) -> None:
        self.xs = np.arange(x0, x1 + STEP / 2, STEP)
        self.ys = np.arange(y0, y1 + STEP / 2, STEP)
        self.shape = (len(self.ys), len(self.xs))

    def far(self) -> np.ndarray:
        return np.full(self.shape, FAR)

    def draw(self, field: np.ndarray, shape: Shape, reach: float) -> None:
        """Lower `field` to the distance from this copper, as far out as `reach`."""
        x0, y0, x1, y1 = shape.box
        i0, i1 = np.searchsorted(self.xs, (x0 - reach, x1 + reach))
        j0, j1 = np.searchsorted(self.ys, (y0 - reach, y1 + reach))
        if i0 >= i1 or j0 >= j1:
            return
        x, y = np.meshgrid(self.xs[i0:i1], self.ys[j0:j1])
        gap = np.full(x.shape, FAR)
        inside = np.zeros(x.shape, bool)
        for ax, ay, bx, by in edges_of(shape.points):
            dx, dy = bx - ax, by - ay
            size = dx * dx + dy * dy
            t = np.clip(((x - ax) * dx + (y - ay) * dy) / size, 0, 1) if size else 0.0
            gap = np.minimum(gap, np.hypot(x - ax - t * dx, y - ay - t * dy))
            if len(shape.points) > 2 and ay != by:
                inside ^= ((ay > y) != (by > y)) & (x < (bx - ax) * (y - ay) / (by - ay) + ax)
        gap[inside] = 0
        part = field[j0:j1, i0:i1]
        np.minimum(part, gap - shape.radius, out=part)

    def cell(self, x: float, y: float) -> tuple[int, int] | None:
        i, j = round((x - self.xs[0]) / STEP), round((y - self.ys[0]) / STEP)
        return (j, i) if 0 <= j < self.shape[0] and 0 <= i < self.shape[1] else None


def _pieces(free: np.ndarray) -> np.ndarray:
    """Number each connected area of `free` from 1; 0 is not free."""
    ids = np.zeros(free.shape, int)
    parent = [0]

    def find(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    before: list[tuple[int, int, int]] = []
    for j, row in enumerate(free):
        change = np.flatnonzero(np.diff(np.concatenate(([0], row.astype(np.int8), [0]))))
        now = []
        for a, b in change.reshape(-1, 2).tolist():
            touching = [n for c, d, n in before if c < b and a < d]
            if touching:
                own = min(find(n) for n in touching)
                for n in touching:
                    parent[find(n)] = own
            else:
                own = len(parent)
                parent.append(own)
            ids[j, a:b] = own
            now.append((a, b, own))
        before = now
    return np.array([find(n) for n in range(len(parent))])[ids]


def _spokes(grid: _Grid, pieces: np.ndarray, shape: Shape, turn: float) -> list[int]:
    """The fill pieces that a pad's four thermal spokes reach, once per spoke."""
    x0, y0, x1, y1 = shape.box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    a = math.radians(turn)
    found = []
    for k in range(4):
        dx, dy = math.cos(a + k * math.pi / 2), math.sin(a + k * math.pi / 2)
        # Walk out from the pad's far side, which is safe for any pad shape.
        edge = min((x1 - x0) / 2 / max(abs(dx), 1e-9), (y1 - y0) / 2 / max(abs(dy), 1e-9))
        spot = grid.cell(cx + dx * (edge + RELIEF + THIN), cy + dy * (edge + RELIEF + THIN))
        if spot and pieces[spot]:
            found.append(int(pieces[spot]))
    return found


def pour(plan: Plan, design: Design, machine: Machine) -> Design:
    """The board with ground areas, unfilled, and vias that join them.

    Every ground pin already has a track, so the pour is extra copper. A layer is left out if a
    pad there would hang on a single thermal spoke or on an area joined to nothing else.
    """
    grounds = [n for n in plan.nets if is_ground(n)]
    board = design.board
    if not grounds or machine.kind != "fab" or len(board.outline) != 1:
        return design
    net = max(grounds, key=lambda n: len(plan.nets[n]))
    xs, ys = [p[0] for p in board.outline[0]], [p[1] for p in board.outline[0]]
    room = max(edge_room(machine), 0.5 if machine.edge_clearance is None else 0)
    x0, y0, x1, y1 = min(xs) + room, min(ys) + room, max(xs) - room, max(ys) - room
    square = len(board.outline[0]) == 4 and len(set(xs)) == len(set(ys)) == 2
    if not square or min(x1 - x0, y1 - y0) < 1 or (x1 - x0) * (y1 - y0) / STEP**2 > MAX_CELLS:
        return design
    two = machine.max_layers > 1 and machine.plated_holes
    layers = ["F.Cu", "B.Cu"] if two else ["F.Cu"]
    grid = _Grid(x0, y0, x1, y1)
    clear = max(CLEAR, gap_limit(machine))
    drill = max(machine.min_drill, HOLE)
    ring = machine.min_annular if machine.min_via_annular is None else machine.min_via_annular
    size = round(drill + 2 * max(ring or 0, RIM), 3)
    reach = size / 2 + max(clear, HOLE_ROOM) + 0.3
    shapes = board_shapes(design)
    foreign = {name: grid.far() for name in layers}
    own = {name: grid.far() for name in layers}
    for shape in shapes:
        for name in shape.layers & set(layers):
            grid.draw((own if shape.net == net else foreign)[name], shape, reach)
    cells_x, cells_y = np.meshgrid(grid.xs, grid.ys)
    rim = np.minimum.reduce([cells_x - x0, x1 - cells_x, cells_y - y0, y1 - cells_y])
    pads = [s for s in shapes if s.kind == "pad" and s.net == net]
    relief = {name: grid.far() for name in layers}
    for shape in pads:
        for name in shape.layers & set(layers):
            grid.draw(relief[name], shape, RELIEF + THIN)
    free = {
        name: (foreign[name] >= clear + THIN / 2) & (rim >= THIN / 2)
        & (relief[name] >= RELIEF + THIN / 2)
        for name in layers
    }  # fmt: skip
    pieces = {name: _pieces(free[name]) for name in layers}
    vias = []
    if two:
        safe = np.minimum.reduce(
            [foreign[n] - max(clear, HOLE_ROOM + drill / 2 - size / 2) for n in layers]
            + [own[n] - HOLE_ROOM for n in layers] + [rim]
        ) >= size / 2 + STEP  # fmt: skip
        vias = _stitch(grid, safe & free["F.Cu"] & free["B.Cu"], pieces, (x1 - x0) * (y1 - y0))
    turns = [
        (s, t) for s in pads
        for t in ((0.0, 45.0) if board.pads[s.index].shape == "circle"
                  else (board.pads[s.index].rotation,))
    ]  # fmt: skip
    def holds(name: str, vias: list[tuple[float, float]]) -> bool:
        """Whether every ground pad on this layer gets two spokes and company."""
        held: dict[int, set] = {}
        for x, y in vias:
            held.setdefault(int(pieces[name][grid.cell(x, y)]), set()).add((x, y))
        for shape in shapes:
            spot = grid.cell(*shape.at)
            if spot and shape.net == net and shape.kind != "pad" and name in shape.layers:
                held.setdefault(int(pieces[name][spot]), set()).add((shape.kind, shape.index))
        reached = [(s, _spokes(grid, pieces[name], s, t)) for s, t in turns if name in s.layers]
        for shape, found in reached:
            for n in found:
                held.setdefault(n, set()).add(("pad", shape.index))
        starved = any(
            len(found) == 1 or any(len(held[n]) < 2 for n in found) for _, found in reached
        )
        return bool(held) and not starved

    good = [name for name in layers if holds(name, vias)]
    if len(good) < 2:
        # Without the other layer's area the vias join nothing.
        vias = []
        good = [name for name in good if holds(name, vias)]
    if not good:
        return design
    zone = Zone(net=net, layers=good, polygon=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    added = [Via(net=net, x=x, y=y, size=size, drill=drill, layers=["F.Cu", "B.Cu"]) for x, y in vias]
    return design.model_copy(
        update={
            "board": board.model_copy(
                update={"zones": [*board.zones, zone], "vias": [*board.vias, *added]}
            )
        }
    )


def _stitch(grid: _Grid, safe, pieces: dict, area: float) -> list[tuple[float, float]]:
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
