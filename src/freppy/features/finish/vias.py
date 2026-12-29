from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

from ...checks.names import is_ground
from ...machine.shapes import (
    Shape,
    board_shapes,
    bores,
    copper_layers,
    drawings,
    fills,
    keepouts,
    outline_edges,
)
from ...models import Design, Track, Via
from ...route.field import Grid, cells_inside, edge_field, shape_distance
from .model import Options
from .raw import Raw
from .routes import crowded
from .rules import BoardRules

STEP = 0.2
CELLS = 600_000
# A via this near to a pad would draw its solder away.
OFF_PAD = 0.15
NEAR_PAD = 2.5
HAS_VIA = 1.5
_CHIP = re.compile(r"^(U|IC|Q|VR|REG)\d", re.IGNORECASE)
_PLUG = re.compile(r"^(J|P|X|CN|CON|H|TP|SW|K|BT)\d", re.IGNORECASE)


@dataclass
class Stitched:
    ground: str | None = None
    vias: list[Via] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)


def _area(loop) -> float:
    x, y = np.array(loop).T
    return abs(float(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))) / 2


def ground_net(design: Design) -> str | None:
    """The ground net with the most poured copper, or else with the most pads."""
    poured: Counter[str] = Counter()
    pads = Counter(p.net for p in design.board.pads if is_ground(p.net))
    for s in fills(design.board):
        if is_ground(s.net):
            poured[s.net] += _area(s.points)
    best = poured or pads
    return max(sorted(best), key=lambda n: best[n]) if best else None


def _eroded(mask: np.ndarray, reach: float) -> np.ndarray:
    """The points whose whole surroundings up to `reach` cells are set."""
    n = math.ceil(reach)
    out = mask.copy()
    for dy in range(-n, n + 1):
        for dx in range(-n, n + 1):
            if (dx or dy) and math.hypot(dx, dy) <= reach:
                out &= np.roll(mask, (dy, dx), (0, 1))
    return out


class _Map:
    """Where a ground via may stand, and why not elsewhere."""

    def __init__(self, design: Design, raw: Raw, rules: BoardRules, net: str, options: Options) -> None:
        board = design.board
        self.design, self.rules, self.net = design, rules, net
        rule = rules.of(net)
        self.size, self.drill = rule.via, rule.drill
        self.stack = copper_layers(board)
        points = [p for loop in board.outline for p in loop]
        points = points or [(p.x, p.y) for p in board.pads]
        low, high = np.min(points, axis=0), np.max(points, axis=0)
        w, h = high - low
        step = max(STEP, round(math.sqrt(w * h / CELLS), 3))
        self.grid = g = Grid((*map(float, low), *map(float, high)), step, 3)
        r = self.size / 2
        shape = (g.h, g.w)
        self.why: dict[str, np.ndarray] = {}
        solid = board_shapes(design) + drawings(design)

        def near(shapes, room) -> np.ndarray:
            out = np.zeros(shape, bool)
            for s in shapes:
                need = room(s) if callable(room) else room
                rows, cols = g.window(s.box, need)
                if rows.start >= rows.stop or cols.start >= cols.stop:
                    continue
                x, y = np.meshgrid(g.xs[cols], g.ys[rows])
                out[rows, cols] |= shape_distance(s, x, y) < need
            return out

        def gap(s) -> float:
            return r + rules.around(s, net)

        self.near = near
        others = [s for s in solid if s.kind != "hole" and s.net != net]
        self.why["other nets"] = near(others, gap)
        if not options.through_planes:
            pours = [s for s in fills(board) if s.net != net]
            covered = np.zeros(shape, bool)
            for s in pours:
                covered.ravel()[cells_inside(g, s.points)] = True
            reach = (r + rule.clearance) / g.step
            self.why["pours of other nets"] = ~_eroded(~covered, reach) if pours else covered
        holes = [s for s in board_shapes(design) if s.kind == "hole"] + bores(design)
        self.why["holes"] = near(holes, self.drill / 2 + rules.hole_to_hole) | near(
            [s for s in holes if s.net != net], r + rules.hole_gap
        )
        self.why["pads"] = near([s for s in solid if s.kind == "pad" and s.net == net], r + OFF_PAD)
        shut = keepouts(board) + [
            Shape("keepout", None, tuple(p), 0.0, on) for on, p in raw.no_vias if on & set(self.stack)
        ]
        self.why["keep-out areas"] = near(shut, r)
        if not options.under_parts:
            yards = [Shape("body", None, tuple(p), 0.0, frozenset(), ref) for ref, _, p in raw.yards]
            self.why["parts"] = near(yards, r)
        edges = outline_edges(board)
        reach = r + rules.edge
        if len(edges):
            self.why["the board edge"] = edge_field(g, edges, reach + 1) < reach
        self.poured: dict[str, np.ndarray] = {}
        for n in self.stack:
            inside = np.zeros(shape, bool)
            for s in fills(board):
                if s.net == net and n in s.layers:
                    inside.ravel()[cells_inside(g, s.points)] = True
            self.poured[n] = _eroded(inside, r / g.step + 1)
        self.sides = sum(self.poured.values(), np.zeros(shape, int))
        self.free = ~np.logical_or.reduce(list(self.why.values()))
        self.own = [(v.x, v.y) for v in board.vias if v.net == net]
        self.own += [(p.x, p.y) for p in board.pads if p.net == net and p.drill and p.plated]
        self.made: list[Via] = []

    def cell(self, x: float, y: float) -> tuple[int, int] | None:
        g = self.grid
        col, row = round((x - g.x0) / g.step), round((y - g.y0) / g.step)
        return (row, col) if 0 <= row < g.h and 0 <= col < g.w else None

    def nearest(self, x: float, y: float, reach: float, allowed: np.ndarray) -> tuple[float, float] | None:
        at = self.cell(x, y)
        if at is None:
            return None
        g, n = self.grid, math.ceil(reach / self.grid.step)
        rows = slice(max(0, at[0] - n), at[0] + n + 1)
        cols = slice(max(0, at[1] - n), at[1] + n + 1)
        r, c = np.nonzero(allowed[rows, cols])
        if not len(r):
            return None
        d = np.hypot(g.xs[c + cols.start] - x, g.ys[r + rows.start] - y)
        k = int(np.argmin(d))
        if d[k] > reach:
            return None
        return round(float(g.xs[c[k] + cols.start]), 4), round(float(g.ys[r[k] + rows.start]), 4)

    def apart(self, x: float, y: float) -> float:
        return min((math.dist((x, y), p) for p in self.own), default=math.inf)

    def add(self, x: float, y: float) -> Via:
        via = Via(net=self.net, x=x, y=y, size=self.size, drill=self.drill, layers=self.stack)
        self.made.append(via)
        self.own.append((x, y))
        # The next via must not break the rule between two holes.
        s = Shape("hole", self.net, ((x, y),), self.drill / 2, frozenset(self.stack))
        self.free &= ~self.near([s], self.drill / 2 + self.rules.hole_to_hole)
        return via

    def reason(self, x: float, y: float) -> str | None:
        """What forbids a via here. None when there is no ground on two sides to join."""
        at = self.cell(x, y)
        if at is None or self.sides[at] < 2:
            return None
        return next((name for name, mask in self.why.items() if mask[at]), "other vias")


def _along(loop, spacing: float, inset: float):
    """Points beside the board edge, on both sides because a loop may run either way."""
    ring = [*loop, loop[0]]
    left = spacing / 2
    for (ax, ay), (bx, by) in pairwise(ring):
        length = math.dist((ax, ay), (bx, by))
        if not length:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        at = left
        while at < length:
            x, y = ax + ux * at, ay + uy * at
            yield (x - uy * inset, y + ux * inset), (x + uy * inset, y - ux * inset)
            at += spacing
        left = at - length


def chip_pads(design: Design, net: str) -> list:
    """Ground pads of chips that sit on one side of the board only."""
    pins: dict[str, set[str]] = defaultdict(set)
    for p in design.board.pads:
        pins[p.ref].add(p.number)
    return [
        p for p in design.board.pads
        if p.net == net and not p.drill and any(n.endswith(".Cu") for n in p.layers)
        and (_CHIP.match(p.ref) or (len(pins[p.ref]) > 5 and not _PLUG.match(p.ref)))
    ]  # fmt: skip


def stitch(design: Design, raw: Raw, rules: BoardRules, options: Options) -> Stitched:
    """Ground vias near chips, along the edge and across the ground areas, where all rules hold."""
    net = options.ground or ground_net(design)
    done = Stitched(ground=net)
    if net is None:
        done.notes.append("No ground net was found. Name one to get ground vias.")
        return done
    if not any(p.net == net for p in design.board.pads):
        raise ValueError(f"no pad is on a net called {net}")
    if rules.side or len(copper_layers(design.board)) < 2:
        done.notes.append("The board has copper on one side only, so ground vias join nothing.")
        return done
    m = _Map(design, raw, rules, net, options)
    _chips(design, m, done)
    joins = m.sides >= 2
    if not joins.any():
        done.notes.append(f"{net} is not poured on two layers above each other, so there is nothing "
                          "to stitch between areas.")  # fmt: skip
    else:
        _edge(design, m, options.spacing, joins)
        _areas(m, options.spacing, joins, done)
    done.vias = m.made
    count = len(design.board.tracks), len(design.board.vias)
    board = design.board
    for _ in range(3):
        trial = design.model_copy(
            update={"board": board.model_copy(update={
                "vias": [*board.vias, *done.vias], "tracks": [*board.tracks, *done.tracks]})}
        )  # fmt: skip
        if net not in crowded(trial, rules, *count):
            return done
        # The map is checked on a grid; this is the exact test, one via at a time.
        done.vias = [v for v in done.vias if not _tight(design, rules, [v], [])]
        done.tracks = [t for t in done.tracks if not _tight(design, rules, [], [t])]
    return done


def _tight(design: Design, rules: BoardRules, vias: list[Via], tracks: list[Track]) -> bool:
    board = design.board
    trial = board.model_copy(
        update={"vias": [*board.vias, *vias], "tracks": [*board.tracks, *tracks]}
    )
    return bool(
        crowded(design.model_copy(update={"board": trial}), rules, len(board.tracks), len(board.vias))
    )


def _edge(design: Design, m: _Map, spacing: float, joins: np.ndarray) -> None:
    inset = m.rules.edge + m.size / 2 + m.grid.step
    for loop in design.board.outline:
        if len(loop) < 3:
            continue
        for pair in _along(loop, spacing, inset):
            for x, y in pair:
                spot = m.nearest(x, y, min(1.0, spacing / 4), m.free & joins)
                if spot and m.apart(*spot) >= 0.7 * spacing:
                    m.add(*spot)


def _areas(m: _Map, spacing: float, joins: np.ndarray, done: Stitched) -> None:
    r, c = np.nonzero(joins)
    g = m.grid
    x0, x1, y0, y1 = g.xs[c.min()], g.xs[c.max()], g.ys[r.min()], g.ys[r.max()]
    nx, ny = int((x1 - x0) / spacing), int((y1 - y0) / spacing)
    left, top = (x0 + x1 - nx * spacing) / 2, (y0 + y1 - ny * spacing) / 2
    for i in range(ny + 1):
        for j in range(nx + 1):
            x, y = left + j * spacing, top + i * spacing
            if m.apart(x, y) < 0.7 * spacing:
                continue
            spot = m.nearest(x, y, spacing / 4, m.free & joins)
            if spot is None:
                if why := m.reason(x, y):
                    done.skipped[why] += 1
            elif m.apart(*spot) >= 0.7 * spacing:
                m.add(*spot)


def _chips(design: Design, m: _Map, done: Stitched) -> None:
    rule = m.rules.of(m.net)
    for pad in chip_pads(design, m.net):
        layer = next(n for n in m.stack if n in pad.layers)
        reach = math.hypot(pad.width, pad.height) / 2
        if m.apart(pad.x, pad.y) < reach + HAS_VIA - min(pad.width, pad.height) / 2:
            continue
        elsewhere = np.logical_or.reduce([a for n, a in m.poured.items() if n != layer])
        allowed = m.free & elsewhere
        spot = m.nearest(pad.x, pad.y, reach + NEAR_PAD, allowed)
        if spot is None:
            done.skipped["no room near a chip pad"] += 1
            continue
        cell = m.cell(*spot)
        width = max(rule.width, m.rules.width, min(0.4, pad.width, pad.height))
        track = Track(net=m.net, x1=pad.x, y1=pad.y, x2=spot[0], y2=spot[1], width=width, layer=layer)
        joined = bool(m.poured[layer][cell])
        if not joined and (_tight(design, m.rules, [], [track]) or _barred(design, m, track)):
            done.skipped["no way to a chip pad"] += 1
            continue
        m.add(*spot)
        if not joined:
            done.tracks.append(track)


def _barred(design: Design, m: _Map, t: Track) -> bool:
    """Whether a short track comes too near to a hole, a keep-out or the edge."""
    line = Shape("track", t.net, ((t.x1, t.y1), (t.x2, t.y2)), t.width / 2, frozenset([t.layer]))
    n = max(2, math.ceil(math.dist(*line.points) / 0.05))
    x = np.linspace(t.x1, t.x2, n)
    y = np.linspace(t.y1, t.y2, n)
    half = t.width / 2
    holes = [s for s in board_shapes(design) if s.kind == "hole"] + bores(design)
    for s in holes:
        if s.net != t.net and float(shape_distance(s, x, y).min()) < half + m.rules.hole_gap:
            return True
    for s in keepouts(design.board):
        if t.layer in s.layers and float(shape_distance(s, x, y).min()) < half:
            return True
    for ax, ay, bx, by in outline_edges(design.board):
        edge = Shape("edge", None, ((ax, ay), (bx, by)), 0.0, frozenset())
        if float(shape_distance(edge, x, y).min()) < half + m.rules.edge:
            return True
    return False
