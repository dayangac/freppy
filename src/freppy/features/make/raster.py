from __future__ import annotations

import math

import numpy as np


def components(mask: np.ndarray) -> np.ndarray:
    """Labels of the connected areas, 0 where `mask` is false. Corners do not connect."""
    high, wide = mask.shape
    padded = np.zeros((high, wide + 2), np.int8)
    padded[:, 1:-1] = mask
    edge = np.diff(padded, axis=1)
    row, start = np.nonzero(edge == 1)
    stop = np.nonzero(edge == -1)[1]
    line = row * (wide + 2)
    below = line + wide + 2
    first = np.searchsorted(line + stop, below + start, side="right")
    last = np.searchsorted(line + start, below + stop, side="left")
    count = np.maximum(last - first, 0)
    a = np.repeat(np.arange(len(row)), count)
    b = np.repeat(first - np.cumsum(count) + count, count) + np.arange(count.sum())
    root = np.arange(len(row))
    while True:
        ra, rb = root[a], root[b]
        differ = ra != rb
        if not differ.any():
            break
        np.minimum.at(root, np.maximum(ra, rb)[differ], np.minimum(ra, rb)[differ])
        while (root[root] != root).any():
            root = root[root]
    name = np.unique(root, return_inverse=True)[1] + 1
    change = np.zeros((high, wide + 1), np.int32)
    change[row, start] = name
    np.subtract.at(change, (row, stop), name)
    return np.cumsum(change, axis=1, dtype=np.int32)[:, :wide]


def sweep(
    mask: np.ndarray,
    points: np.ndarray,
    radii: np.ndarray,
    step: float,
    origin: tuple[float, float],
) -> None:
    """Set every cell whose centre a round tool passes over. `points` is (n, 2) in millimetres,
    `radii` has one value per segment, and cell (r, c) is centred on origin + (c, r) * step."""
    for box, near, r in _passes(mask.shape, points, radii, step, origin):
        mask[box] |= near <= r * r


def closest(
    shape: tuple[int, int],
    points: np.ndarray,
    radii: np.ndarray,
    step: float,
    origin: tuple[float, float],
) -> np.ndarray:
    """For every cell the squared distance in cells to the way through `points`. Only cells that a
    pass of `sweep` covers are filled, the others are infinitely far."""
    out = np.full(shape, np.inf, np.float32)
    for box, near, r in _passes(shape, points, radii, step, origin):
        part = out[box]
        np.minimum(part, near, out=part, where=near <= r * r)
    return out


def _passes(shape, points, radii, step, origin):
    """The cells around every segment and their squared distances to it, both in cells."""
    x = (points[:, 0] - origin[0]) / step
    y = (points[:, 1] - origin[1]) / step
    high, wide = shape
    for i in range(max(len(points) - 1, 0)):
        r = radii[i] / step
        if not r > 0:
            continue
        ax, ay, bx, by = x[i], y[i], x[i + 1], y[i + 1]
        c0, c1 = max(math.ceil(min(ax, bx) - r), 0), min(math.floor(max(ax, bx) + r), wide - 1)
        r0, r1 = max(math.ceil(min(ay, by) - r), 0), min(math.floor(max(ay, by) + r), high - 1)
        if c0 > c1 or r0 > r1:
            continue
        px = np.arange(c0, c1 + 1) - ax
        py = (np.arange(r0, r1 + 1) - ay)[:, None]
        ux, uy = bx - ax, by - ay
        size = ux * ux + uy * uy
        t = np.clip((px * ux + py * uy) / size, 0, 1) if size else 0.0
        yield np.s_[r0 : r1 + 1, c0 : c1 + 1], (px - t * ux) ** 2 + (py - t * uy) ** 2, r
