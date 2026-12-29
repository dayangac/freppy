from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

# Polygons with more edges than this are measured tile by tile.
MANY = 200
TILE = 2.0
FAR = 1e9


@dataclass(frozen=True)
class Blob:
    """A point, a line or a polygon, grown by `radius`. Millimetres, y down."""

    points: np.ndarray
    radius: float = 0.0

    @property
    def box(self) -> tuple[float, float, float, float]:
        (x0, y0), (x1, y1) = self.points.min(0), self.points.max(0)
        r = self.radius
        return x0 - r, y0 - r, x1 + r, y1 + r


def blob(points: Iterable, radius: float = 0.0) -> Blob:
    return Blob(np.asarray(list(points), float).reshape(-1, 2), float(radius))


def _edges(points: np.ndarray) -> np.ndarray:
    if len(points) == 1:
        return np.hstack([points, points])
    if len(points) == 2:
        return np.hstack([points[:1], points[1:]])
    return np.hstack([points, np.roll(points, -1, 0)])


def _to_edges(p: np.ndarray, e: np.ndarray) -> np.ndarray:
    """Distance of each point to the nearest of the edges."""
    out = np.full(len(p), FAR)
    a, d = e[:, :2], e[:, 2:] - e[:, :2]
    size = (d * d).sum(1)
    size[size == 0] = 1
    step = max(1, 2_000_000 // max(1, len(e)))
    for i in range(0, len(p), step):
        w = p[i : i + step, None, :] - a[None]
        t = np.clip((w * d[None]).sum(2) / size, 0, 1)
        gap = w - t[..., None] * d[None]
        out[i : i + step] = np.sqrt((gap * gap).sum(2).min(1))
    return out


def _inside(p: np.ndarray, e: np.ndarray) -> np.ndarray:
    out = np.zeros(len(p), bool)
    e = e[e[:, 1] != e[:, 3]]
    if not len(e):
        return out
    slope = (e[:, 2] - e[:, 0]) / (e[:, 3] - e[:, 1])
    step = max(1, 2_000_000 // len(e))
    for i in range(0, len(p), step):
        x, y = p[i : i + step, :1], p[i : i + step, 1:]
        hit = ((e[:, 1] > y) != (e[:, 3] > y)) & (x < e[:, 0] + (y - e[:, 1]) * slope)
        out[i : i + step] = np.count_nonzero(hit, 1) % 2 == 1
    return out


def _polygon(p: np.ndarray, e: np.ndarray, reach: float) -> np.ndarray:
    """Distance outside, zero inside. Exact up to `reach`, larger beyond it."""
    if len(e) <= MANY:
        return np.where(_inside(p, e), 0, _to_edges(p, e))
    out = np.full(len(p), FAR)
    low, high = np.minimum(e[:, :2], e[:, 2:]), np.maximum(e[:, :2], e[:, 2:])
    tiles = np.floor(p / TILE).astype(int)
    order = np.lexsort(tiles.T)
    cuts = np.flatnonzero(np.any(np.diff(tiles[order], axis=0), 1)) + 1
    for chosen in np.split(order, cuts):
        q = p[chosen]
        lo, hi = q.min(0), q.max(0)
        rows = (high[:, 1] >= lo[1]) & (low[:, 1] <= hi[1])
        near = np.all((high >= lo - reach) & (low <= hi + reach), 1)
        far = _to_edges(q, e[near]) if near.any() else np.full(len(q), FAR)
        out[chosen] = np.where(_inside(q, e[rows & (high[:, 0] >= lo[0])]), 0, far)
    return out


class Grid:
    def __init__(self, box: tuple[float, float, float, float], step: float) -> None:
        self.step, self.x0, self.y0 = step, box[0], box[1]
        self.w = max(1, math.ceil((box[2] - box[0]) / step) + 1)
        self.h = max(1, math.ceil((box[3] - box[1]) / step) + 1)
        self.xs = self.x0 + np.arange(self.w) * step
        self.ys = self.y0 + np.arange(self.h) * step

    def points(self, cells: np.ndarray) -> np.ndarray:
        rows, cols = np.nonzero(cells)
        return np.column_stack([self.xs[cols], self.ys[rows]])

    def window(self, box) -> tuple[slice, slice]:
        x0, x1 = np.searchsorted(self.xs, [box[0], box[2] + 1e-9])
        y0, y1 = np.searchsorted(self.ys, [box[1], box[3] + 1e-9])
        return slice(y0, y1), slice(x0, x1)


class Area:
    """The union of many blobs, such as the copper of one layer."""

    def __init__(self, blobs: Iterable[Blob]) -> None:
        self.blobs = list(blobs)

    def __len__(self) -> int:
        return len(self.blobs)

    @property
    def box(self) -> tuple[float, float, float, float] | None:
        if not self.blobs:
            return None
        found = np.array([b.box for b in self.blobs])
        return (*found[:, :2].min(0), *found[:, 2:].max(0))

    def mask(self, grid: Grid) -> np.ndarray:
        """Which grid points are covered."""
        out = np.zeros((grid.h, grid.w), bool)
        for b in self.blobs:
            rows, cols = grid.window(b.box)
            xs, ys = grid.xs[cols], grid.ys[rows]
            if not len(xs) or not len(ys):
                continue
            here = out[rows, cols]
            if len(b.points) > 2:
                here |= _scan(b.points, xs, ys)
            if b.radius > 0:
                for ax, ay, bx, by in _edges(b.points):
                    r = b.radius
                    box = min(ax, bx) - r, min(ay, by) - r, max(ax, bx) + r, max(ay, by) + r
                    rr, cc = grid.window(box)
                    x, y = np.meshgrid(grid.xs[cc], grid.ys[rr])
                    flat = np.column_stack([x.ravel(), y.ravel()])
                    if len(flat):
                        near = _to_edges(flat, np.array([[ax, ay, bx, by]])) <= r
                        out[rr, cc] |= near.reshape(x.shape)
        return out

    def distance(self, p: np.ndarray, reach: float = 1.0) -> np.ndarray:
        """How far each point is from the area, zero inside. Beyond `reach` only "at least"."""
        best = np.full(len(p), FAR)
        if not len(p):
            return best
        order = np.argsort(p[:, 0])
        xs = p[order, 0]
        for b in sorted(self.blobs, key=lambda b: len(b.points)):
            x0, y0, x1, y1 = b.box
            at = order[slice(*np.searchsorted(xs, [x0 - reach, x1 + reach]))]
            y = p[at, 1]
            at = at[(y >= y0 - reach) & (y <= y1 + reach) & (best[at] > 0)]
            if not len(at):
                continue
            e = _edges(b.points)
            if len(b.points) > 2:
                d = _polygon(p[at], e, reach + b.radius)
            else:
                d = _to_edges(p[at], e)
            best[at] = np.minimum(best[at], np.maximum(d - b.radius, 0))
        return best

    def rim(self, step: float) -> np.ndarray:
        """Points along the edge of every blob, corners included."""
        found = []
        for b in self.blobs:
            e = _edges(b.points)
            if len(b.points) == 1:
                n = max(8, math.ceil(2 * math.pi * b.radius / step))
                a = np.arange(n) * 2 * math.pi / n
                found.append(b.points[0] + b.radius * np.column_stack([np.cos(a), np.sin(a)]))
                continue
            d = e[:, 2:] - e[:, :2]
            size = np.hypot(*d.T)
            for (ax, ay, _, _), (dx, dy), length in zip(e, d, size, strict=True):
                if not length:
                    continue
                t = np.linspace(0, 1, math.ceil(length / step) + 1)
                line = np.column_stack([ax + t * dx, ay + t * dy])
                if not b.radius:
                    found.append(line[:-1])
                    continue
                side = np.array([-dy, dx]) / length * b.radius
                ends = np.array([[ax - dx / length * b.radius, ay - dy / length * b.radius],
                                 [ax + dx + dx / length * b.radius,
                                  ay + dy + dy / length * b.radius]])  # fmt: skip
                found += [line + side, line - side, ends]
        return np.vstack(found) if found else np.empty((0, 2))


def _scan(points: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    crossed = np.zeros((len(ys), len(xs) + 1), bool)
    for ax, ay, bx, by in _edges(points):
        if ay == by:
            continue
        rows = np.arange(*np.searchsorted(ys, sorted((ay, by))))
        at = ax + (ys[rows] - ay) * (bx - ax) / (by - ay)
        crossed[rows, np.searchsorted(xs, at)] ^= True
    return np.logical_xor.accumulate(crossed, axis=1)[:, :-1]


def _grown(cells: np.ndarray) -> np.ndarray:
    out = cells.copy()
    out[1:] |= cells[:-1]
    out[:-1] |= cells[1:]
    side = out.copy()
    out[:, 1:] |= side[:, :-1]
    out[:, :-1] |= side[:, 1:]
    return out


def farthest(a: Area, b: Area, grid: Grid) -> tuple[float, tuple[float, float] | None]:
    """The point of `a` that lies deepest outside `b`, and how far it is from it."""
    if not a.blobs:
        return 0.0, None
    if not b.blobs:
        x0, y0, x1, y1 = a.box
        return math.hypot(x1 - x0, y1 - y0), ((x0 + x1) / 2, (y0 + y1) / 2)
    rim = a.rim(max(0.2, grid.step))
    # A rim point may lie on the grid's blind spot, but is measured exactly.
    points = [rim]
    left, there = a.mask(grid) & ~b.mask(grid), b.mask(grid)
    deep, steps = left, 0
    while True:
        there = _grown(there)
        less = deep & ~there
        if not less.any():
            break
        deep, steps = less, steps + 1
    if deep.any():
        points.append(grid.points(deep)[:3000])
    p = np.vstack(points)
    reach = 1.0
    limit = 4 * (steps + 2) * grid.step + reach
    far = b.distance(p, reach)
    open_ = far > reach
    while open_.any() and reach < 1000:
        reach = min(1000, max(limit, reach * 4))
        far[open_] = b.distance(p[open_], reach)
        open_ = far > reach
    i = int(far.argmax())
    return float(far[i]), (float(p[i, 0]), float(p[i, 1]))
