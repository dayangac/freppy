from __future__ import annotations

import math

import numpy as np

from ..frep import Capsule, Node, Polygon, Rect
from ..machine.shapes import Shape, inside_outline


def to_node(shape: Shape) -> tuple[Node, float]:
    """The kernel node nearest to this shape, and how much its copper still has to grow."""
    p, r = shape.points, shape.radius
    if len(p) < 3:
        (ax, ay), (bx, by) = p[0], p[-1]
        if r > 0:
            return Capsule(ax, ay, bx, by, 2 * r), 0.0
        return Capsule(ax, ay, bx, by, 2e-6), r - 1e-6
    if len(p) == 4 and r >= 0:
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = p
        w, h = math.dist(p[0], p[1]), math.dist(p[1], p[2])
        square = abs((bx - ax) * (cx - bx) + (by - ay) * (cy - by)) < 1e-9
        if square and math.dist((ax + cx, ay + cy), (bx + dx, by + dy)) < 1e-6:
            angle = math.degrees(math.atan2(by - ay, bx - ax))
            return Rect((ax + cx) / 2, (ay + cy) / 2, w + 2 * r, h + 2 * r, angle, r), 0.0
    return Polygon((p,)), r


def shape_distance(shape: Shape, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Distance to the copper on a grid; zero or less inside."""
    node, grow = to_node(shape)
    return node.distance(x, y) - grow


class Grid:
    """Square grid with a blocked border, so stamps near the edge never wrap around."""

    def __init__(self, box: tuple[float, float, float, float], step: float, border: int) -> None:
        self.step = step
        self.x0 = math.floor(box[0] / step) * step - border * step
        self.y0 = math.floor(box[1] / step) * step - border * step
        self.w = math.ceil((box[2] - self.x0) / step) + 1 + border
        self.h = math.ceil((box[3] - self.y0) / step) + 1 + border
        self.n = self.w * self.h
        self.border = border
        self.xs = self.x0 + np.arange(self.w) * step
        self.ys = self.y0 + np.arange(self.h) * step

    def point(self, cell: int) -> tuple[float, float]:
        y, x = divmod(cell, self.w)
        return round(self.x0 + x * self.step, 6), round(self.y0 + y * self.step, 6)

    def window(self, box, reach: float) -> tuple[slice, slice]:
        x0, y0, x1, y1 = box
        return (
            slice(
                max(0, math.floor((y0 - reach - self.y0) / self.step)),
                max(0, min(self.h, math.ceil((y1 + reach - self.y0) / self.step) + 1)),
            ),
            slice(
                max(0, math.floor((x0 - reach - self.x0) / self.step)),
                max(0, min(self.w, math.ceil((x1 + reach - self.x0) / self.step) + 1)),
            ),
        )


def cells_inside(grid: Grid, points) -> np.ndarray:
    """Flat indices of the grid points inside a polygon, by row, so large pours stay cheap."""
    crossed = np.zeros((grid.h, grid.w + 1), bool)
    for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]], strict=True):
        if ay == by:
            continue
        low, high = np.searchsorted(grid.ys, sorted((ay, by)))
        rows = np.arange(low, high)
        at = ax + (grid.ys[rows] - ay) * (bx - ax) / (by - ay)
        crossed[rows, np.searchsorted(grid.xs, at)] ^= True
    return np.flatnonzero(np.logical_xor.accumulate(crossed, axis=1)[:, :-1])


class Clearance:
    """Per layer: distance to the nearest net, that net, and distance to the nearest other net."""

    def __init__(self, grid: Grid, layers: int, reach: float) -> None:
        self.grid, self.reach = grid, reach
        size = (layers, grid.h, grid.w)
        self.first = np.full(size, reach)
        self.second = np.full(size, reach)
        self.net = np.full(size, -1, np.int32)

    def add(self, shape: Shape, layers: list[int], net: int) -> None:
        rows, cols = self.grid.window(shape.box, self.reach)
        if rows.start >= rows.stop or cols.start >= cols.stop:
            return
        x, y = np.meshgrid(self.grid.xs[cols], self.grid.ys[rows])
        d = shape_distance(shape, x, y)
        for layer in layers:
            first = self.first[layer, rows, cols]
            second = self.second[layer, rows, cols]
            owner = self.net[layer, rows, cols]
            same = owner == net
            closer = ~same & (d < first)
            second[...] = np.where(closer, first, np.where(same, second, np.minimum(second, d)))
            first[...] = np.minimum(first, d)
            owner[closer] = net

    def to_others(self, net: int) -> np.ndarray:
        """Distance from every cell to copper of any net but `net`."""
        return np.where(self.net == net, self.second, self.first)


def edge_field(grid: Grid, edges: np.ndarray, reach: float) -> np.ndarray:
    """Distance to the board edge, zero outside the board, capped at `reach`."""
    d = np.full((grid.h, grid.w), reach)
    for ax, ay, bx, by in edges:
        ends = ((ax, ay), (bx, by)) if (ax, ay) != (bx, by) else ((ax, ay),)
        shape = Shape("edge", None, ends, 0.0, frozenset())
        rows, cols = grid.window(shape.box, reach)
        if rows.start >= rows.stop or cols.start >= cols.stop:
            continue
        x, y = np.meshgrid(grid.xs[cols], grid.ys[rows])
        d[rows, cols] = np.minimum(d[rows, cols], shape_distance(shape, x, y))
    x, y = np.meshgrid(grid.xs, grid.ys)
    d[~inside_outline(edges, x.ravel(), y.ravel()).reshape(x.shape)] = 0
    return d
