from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import pairwise

import numpy as np

from ...machine.shapes import (
    OUTER,
    Shape,
    board_shapes,
    bores,
    copper_layers,
    drawings,
    fills,
    keepouts,
    outline_edges,
    ties,
)
from ...models import Design, Track, Via
from ...route.field import Grid, cells_inside, edge_field, shape_distance
from ...route.search import INF, Budget, OutOfWork, find_path, moves
from .joined import joined
from .rules import BoardRules

STEP = 0.05
CELLS = 250_000
# The usual length of the spokes between a pad and the copper area around it.
SPOKE = 0.5
MARGIN = 6.0
WORK = 1_500_000
VIA_MM = 2.5
# Between two grid points a track comes at most this much nearer to a round obstacle.
SAG = 0.003
SLACK = 5e-5
FIXED = ("edge", "keepout", "hole")


@dataclass
class Way:
    """A path for one connection. `blocked_by` is empty when it is free."""

    tracks: list[Track]
    vias: list[Via]
    blocked_by: list[Shape] = field(default_factory=list)
    at: tuple[float, float] | None = None


def closest(one: list[Shape], two: list[Shape]) -> list[Shape]:
    """The two points, one of each side, that lie nearest to each other."""
    rows = [[(s, p) for s in side for p in s.points] for side in (one, two)]
    a, b = (np.array([p for _, p in row]) for row in rows)
    best, pair = math.inf, (0, 0)
    for start in range(0, len(a), 500):
        part = a[start : start + 500]
        far = np.hypot(part[:, None, 0] - b[None, :, 0], part[:, None, 1] - b[None, :, 1])
        i, j = np.unravel_index(int(far.argmin()), far.shape)
        if far[i, j] < best:
            best, pair = float(far[i, j]), (start + int(i), int(j))
    found = (row[k] for row, k in zip(rows, pair, strict=True))
    return [replace(s, points=(tuple(p),), radius=0.0, at=tuple(p)) for s, p in found]


def _ends(design: Design, solid: list[Shape], link) -> tuple[list[list[Shape]], list[Shape]]:
    """All copper joined to either pad of a link, and the two pads."""
    net, *ends = link
    own = [s for s in solid + fills(design.board) if s.net == net]
    group = joined(own, ties(design))
    sides, near = [], []
    for end in ends:
        at = next(i for i, s in enumerate(own) if s.kind == "pad" and (s.ref, s.pin) == (end.ref, end.pin))
        sides.append([s for s, g in zip(own, group, strict=True) if g == group[at]])
        near.append(own[at])
    return sides, near


class Probe:
    """A fine grid around one open connection, with the room each other net asks for."""

    def __init__(
        self, design: Design, rules: BoardRules, link, width: float, via: float, drill: float,
        *, without_ref: str | None = None,
        margin: float = MARGIN, step: float = STEP, align: int = 0, sag: float = 0.0,
        sides: tuple[list[Shape], list[Shape]] | None = None,
    ) -> None:  # fmt: skip
        self.net = link[0]
        self.width, self.via, self.drill = width, via, drill
        board = design.board
        self.stack = copper_layers(board)
        self.layers = [n for n in OUTER if n in self.stack] or self.stack[:1]
        # Inner layers count as free for tracks only where the board has tracks on them already.
        used = {t.layer for t in board.tracks}
        inner = [n for n in self.stack if n not in self.layers and n in used]
        self.sets = [self.layers, *([n] for n in inner)]
        self.sets += [[o, n] for n in inner for o in self.layers]
        if rules.side:
            self.layers = [rules.side]
            self.sets = [self.layers]
        solid = board_shapes(design) + drawings(design)
        solid = [
            s for s in solid
            if not (without_ref and s.kind == "pad" and s.ref == without_ref and s.net != self.net)
        ]  # fmt: skip
        if sides:
            self.sides, near = list(sides), closest(*sides)
        else:
            self.sides, near = _ends(design, solid, link)
        boxes = np.array([s.box for s in near])
        low, high = boxes[:, :2].min(0) - margin, boxes[:, 2:].max(0) + margin
        self.box = (*map(float, low), *map(float, high))
        area = (self.box[2] - self.box[0]) * (self.box[3] - self.box[1])
        self.grid = Grid(self.box, max(step, round(math.sqrt(area / CELLS), 3)), 2)
        # Fine-pitch pads leave exact room for one track, on the line through their middle.
        middle = near[-1 if align else 0].at
        self.grid.x0 += (middle[0] - self.grid.x0) % self.grid.step
        self.grid.y0 += (middle[1] - self.grid.y0) % self.grid.step
        self.grid.xs = self.grid.x0 + np.arange(self.grid.w) * self.grid.step
        self.grid.ys = self.grid.y0 + np.arange(self.grid.h) * self.grid.step
        self.sag = sag - SLACK
        self.rules = rules
        self.foreign = [
            s for s in solid + keepouts(board) + list(rules.avoid)
            if s.net is None or s.net != self.net
        ]  # fmt: skip
        self.holes = [s for s in board_shapes(design) if s.kind == "hole"] + bores(design)
        self._measure(outline_edges(board))
        self._spokes(design)

    def _need(self, s: Shape) -> float:
        if s.kind == "keepout":
            return 0.0
        if s.kind == "hole":
            return max(self.rules.hole_gap, self.rules.gap(self.net, None))
        return self.rules.around(s, self.net)

    def _measure(self, edges: np.ndarray) -> None:
        """Per layer the room left at each point, as the half width that copper there may have."""
        g = self.grid
        size = (g.h, g.w)
        most = max(self.width, self.via) / 2 + 0.2
        self.room = {n: np.full(size, most) for n in self.stack}
        self.hard = {n: np.full(size, most) for n in self.stack}
        for s in self.foreign:
            need = self._need(s)
            self._lower(s, need, most, s.layers, s.kind in FIXED)
        self.bore = np.full(size, most)
        for s in self.rules.no_vias:
            if s.layers & set(self.stack):
                rows, cols, d = self._distance(s, most)
                if d is not None:
                    # In terms of the bore, so that the whole ring of a via stays outside.
                    part = self.bore[rows, cols]
                    np.minimum(part, d - (self.via - self.drill) / 2, out=part)
        for s in self.holes:
            if s.net != self.net:
                self._lower(s, self.rules.hole_gap, most, self.stack, True)
            rows, cols, d = self._distance(s, self.rules.hole_to_hole + most)
            if d is not None:
                part = self.bore[rows, cols]
                np.minimum(part, d - self.rules.hole_to_hole, out=part)
        if len(edges):
            d = edge_field(g, edges, most + self.rules.edge) - self.rules.edge
            for n in self.stack:
                np.minimum(self.room[n], d, out=self.room[n])
                np.minimum(self.hard[n], d, out=self.hard[n])

    def _spokes(self, design: Design) -> None:
        """Ways close to a pad inside a copper area cut the spokes that join the two."""
        poured = {(z.net, n) for z in design.board.zones if not z.keepout for n in z.layers}
        self.dear = {n: np.ones((self.grid.h, self.grid.w)) for n in self.stack}
        for s in self.foreign:
            if s.kind != "pad":
                continue
            for name in s.layers & set(self.stack):
                if (s.net, name) not in poured:
                    continue
                reach = SPOKE + self.width / 2
                rows, cols, d = self._distance(s, reach)
                if d is not None:
                    part = self.dear[name][rows, cols]
                    np.maximum(part, np.where(d < reach, 3.0, 1.0), out=part)

    def _distance(self, s: Shape, reach: float):
        rows, cols = self.grid.window(s.box, reach)
        if rows.start >= rows.stop or cols.start >= cols.stop:
            return rows, cols, None
        x, y = np.meshgrid(self.grid.xs[cols], self.grid.ys[rows])
        return rows, cols, shape_distance(s, x, y)

    def _lower(self, s: Shape, need: float, most: float, layers, hard: bool) -> None:
        rows, cols, d = self._distance(s, need + most)
        if d is None:
            return
        for name in layers:
            if name not in self.room:
                continue
            for field_ in (self.room, self.hard) if hard else (self.room,):
                part = field_[name][rows, cols]
                np.minimum(part, d - need, out=part)

    # Searches

    def _cells(self, side: list[Shape], layers: list[str]) -> dict[int, float]:
        """Grid points on the copper of one side, counted through the layers."""
        found: dict[int, float] = {}
        g = self.grid
        for s in side:
            on = [k for k, n in enumerate(layers) if n in s.layers]
            if not on:
                continue
            if s.kind == "fill":
                flat = cells_inside(g, s.points)
            else:
                rows, cols, d = self._distance(s, 0)
                if d is None:
                    continue
                r, c = np.nonzero(d <= -min(0.02, s.radius / 2))
                flat = (r + rows.start) * g.w + c + cols.start
            row, col, edge = flat // g.w, flat % g.w, g.border
            inner = (row >= edge) & (row < g.h - edge) & (col >= edge) & (col < g.w - edge)
            flat = flat[inner]
            for k in on:
                found.update(dict.fromkeys((flat + k * g.n).tolist(), 0.0))
        return found

    def _border(self, blocked: np.ndarray) -> np.ndarray:
        b = self.grid.border
        blocked[:b], blocked[-b:], blocked[:, :b], blocked[:, -b:] = True, True, True, True
        return blocked

    def via_spots(self) -> np.ndarray:
        fits = self.bore >= self.drill / 2 + self.sag
        for n in self.stack:
            fits = fits & (self.room[n] >= self.via / 2 + self.sag)
        return ~self._border(~fits)

    def search(self, soft: float = 0.0, layers: list[str] | None = None) -> list[int] | None:
        """Cells of the best way. With `soft`, foreign copper may be crossed at that cost."""
        layers = layers or self.layers
        half = self.width / 2 + self.sag
        cost = []
        for n in layers:
            step = np.ones(self.room[n].shape) if soft else self.dear[n].copy()
            if soft:
                step[self.room[n] < half] = soft
                shut = self.hard[n] < half
            else:
                shut = self.room[n] < half
            step[self._border(shut)] = INF
            cost.append(step.ravel())
        sides = [self._cells(s, layers) for s in self.sides]
        if not all(sides):
            return None
        for side in sides:
            for i in side:
                k, cell = divmod(i, self.grid.n)
                cost[k][cell] = min(cost[k][cell], 1.0)
        via = None
        if len(layers) > 1:
            price = np.where(self.via_spots(), VIA_MM / self.grid.step, INF)
            if soft:
                hard = self._border(
                    np.minimum.reduce([self.hard[n] for n in self.stack]) < self.via / 2 + self.sag
                ) | (self.bore < self.drill / 2 + self.sag)
                price = np.where(hard, INF, np.minimum(price, soft * self.via / self.grid.step))
            via = price.ravel().tolist()
        ends = np.array([i % self.grid.n for i in sides[1]])
        goal = ends[len(ends) // 2]
        table = moves(self.grid.w)
        try:
            return find_path(
                np.concatenate(cost).tolist(), via, self.grid.n, self.grid.w, sides[0], sides[1],
                (int(goal % self.grid.w), int(goal // self.grid.w)), (table, table), 1.0,
                Budget(WORK, time.monotonic() + 30),
            )  # fmt: skip
        except OutOfWork:
            return None

    def way(self, path: list[int], layers: list[str] | None = None) -> Way:
        """The path as tracks and vias, with what stands in its way."""
        layers, n = layers or self.layers, self.grid.n
        tracks, vias, run = [], [], [path[0]]
        w = self.grid.w

        def lay() -> None:
            layer, points = layers[run[0] // n], [i % n for i in run]
            kept = [points[0]]
            for o, p, q in zip(points, points[1:], points[2:], strict=False):
                if q - p != p - o:
                    kept.append(p)
            kept.append(points[-1])
            for p, q in pairwise(kept):
                if p != q:
                    (x1, y1), (x2, y2) = self.grid.point(p), self.grid.point(q)
                    tracks.append(Track(net=self.net, x1=x1, y1=y1, x2=x2, y2=y2,
                                        width=self.width, layer=layer))  # fmt: skip

        for i in path[1:]:
            if i // n != run[-1] // n:
                lay()
                x, y = self.grid.point(i % n)
                vias.append(Via(net=self.net, x=x, y=y, size=self.via, drill=self.drill,
                                layers=self.stack))  # fmt: skip
                run = [i]
            else:
                run.append(i)
        lay()
        found: Counter[int] = Counter()
        spots: dict[int, tuple[float, float]] = {}
        half = self.width / 2 + self.sag
        shapes = [s for s in self.foreign if s.kind not in FIXED]
        for i in path:
            k, cell = divmod(i, n)
            if self.room[layers[k]][cell // w, cell % w] >= half:
                continue
            x, y = self.grid.point(cell)
            for j, s in enumerate(shapes):
                if layers[k] not in s.layers:
                    continue
                reach = half + self._need(s)
                x0, y0, x1, y1 = s.box
                if not (x0 - reach < x < x1 + reach and y0 - reach < y < y1 + reach):
                    continue
                if float(shape_distance(s, np.array([x]), np.array([y]))[0]) < reach:
                    found[j] += 1
                    spots.setdefault(j, (x, y))
        for v in vias:
            for j, s in enumerate(shapes):
                reach = self.via / 2 + self._need(s)
                if float(shape_distance(s, np.array([v.x]), np.array([v.y]))[0]) < reach:
                    found[j] += 5
                    spots.setdefault(j, (v.x, v.y))
        order = [j for j, _ in found.most_common()]
        return Way(tracks, vias, [shapes[j] for j in order], spots[order[0]] if order else None)

    def needs_layer(self) -> bool:
        """Whether one more empty copper layer would join the two sides."""
        spots = self.via_spots()
        return all(self._reach(side, spots) for side in self.sides)

    def _reach(self, side: list[Shape], spots: np.ndarray) -> bool:
        """Whether free tracks lead from one side to a place for a via."""
        half = self.width / 2 + self.sag
        start = self._cells(side, self.layers)
        for k, n in enumerate(self.layers):
            free = ~self._border(self.room[n] < half)
            seen = np.zeros(free.shape, bool)
            flat = [i % self.grid.n for i in start if i // self.grid.n == k]
            if not flat:
                continue
            seen.ravel()[flat] = True
            free |= seen
            # Growing by whole rows and columns keeps this fast without a compiled library.
            while True:
                old = int(seen.sum())
                for axis in (0, 1):
                    seen = _sweep(seen, free, axis)
                if (seen & spots).any():
                    return True
                if int(seen.sum()) == old:
                    break
        return False


def _sweep(seen: np.ndarray, free: np.ndarray, axis: int) -> np.ndarray:
    """Spread along one axis through every free run that holds a seen cell."""
    a, f = (seen.T, free.T) if axis == 0 else (seen, free)
    edges = np.zeros((a.shape[0], a.shape[1] + 1), bool)
    edges[:, 1:-1] = f[:, 1:] != f[:, :-1]
    run = np.cumsum(edges[:, :-1].ravel() | (np.arange(a.size) % a.shape[1] == 0))
    hit = np.zeros(run[-1] + 1, bool)
    hit[run[a.ravel()]] = True
    out = hit[run].reshape(a.shape) & f
    return out.T if axis == 0 else out


def merged(design: Design, way: Way) -> Design:
    board = design.board
    new = {"tracks": [*board.tracks, *way.tracks], "vias": [*board.vias, *way.vias]}
    return design.model_copy(update={"board": board.model_copy(update=new)})


__all__ = ["Probe", "Way", "merged"]
