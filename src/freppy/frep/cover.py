from __future__ import annotations

import itertools
import math

import numpy as np

from .nodes import Node, Polygon

Row = tuple[float, float, float, float, float, float, float]
BANDS = 12
SAME = 1e-4


def cover(shape: Node) -> np.ndarray:
    """Rows for `Boxes` that together contain a shape.

    Boxes, circles and right-angled polygons are covered exactly. Any other polygon is
    covered by up to `BANDS` strips each way, which overstates sloping sides.
    """
    rows: list[Row] = []
    for leaf in shape.leaves:
        if row := leaf.box():
            rows.append(row)
        elif isinstance(leaf, Polygon):
            rows += _polygon(leaf)
        else:
            x0, y0, x1, y1 = leaf.bounds()
            rows.append(_row(x0, y0, x1, y1))
    return np.array(rows, dtype=float).reshape(-1, 7)


def _row(x0: float, y0: float, x1: float, y1: float) -> Row:
    return ((x0 + x1) / 2, (y0 + y1) / 2, 1.0, 0.0, (x1 - x0) / 2, (y1 - y0) / 2, 0.0)


def _polygon(shape: Polygon) -> list[Row]:
    points = np.array([p for loop in shape.loops for p in loop])
    if len(shape.loops) == 1 and len(points) >= 12:
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        r = np.hypot(*(points - centre).T)
        if r.max() - r.min() < 0.01 * r.max():
            return [(float(centre[0]), float(centre[1]), 1.0, 0.0, 0.0, 0.0, float(r.max()))]
    edges = shape.edges
    turn = _tilt(edges)
    c, s = math.cos(turn), math.sin(turn)
    flat = np.stack(
        [c * edges[:, 0] + s * edges[:, 1], c * edges[:, 1] - s * edges[:, 0],
         c * edges[:, 2] + s * edges[:, 3], c * edges[:, 3] - s * edges[:, 2]], axis=1
    )  # fmt: skip
    rects = {
        tuple(round(float(v), 6) for v in r)
        for r in [*_strips(flat), *(r[[1, 0, 3, 2]] for r in _strips(flat[:, [1, 0, 3, 2]]))]
    }
    kept = [
        r for r in sorted(rects)
        if not any(
            o != r and o[0] <= r[0] + SAME and o[1] <= r[1] + SAME
            and o[2] >= r[2] - SAME and o[3] >= r[3] - SAME
            and (o[2] - o[0]) * (o[3] - o[1]) > (r[2] - r[0]) * (r[3] - r[1])
            for o in rects
        )
    ]  # fmt: skip
    rows = []
    for r in kept:
        x, y, _, _, a, b, _ = _row(*r)
        rows.append((c * x - s * y, s * x + c * y, c, s, a, b, 0.0))
    return rows


def _tilt(edges: np.ndarray) -> float:
    """Angle that makes the longest edge horizontal or vertical."""
    dx, dy = edges[:, 2] - edges[:, 0], edges[:, 3] - edges[:, 1]
    k = int(np.argmax(np.hypot(dx, dy)))
    angle = math.atan2(dy[k], dx[k]) % (math.pi / 2)
    return 0.0 if min(angle, math.pi / 2 - angle) < 1e-6 else angle


def _strips(edges: np.ndarray) -> list[np.ndarray]:
    """Rectangles, as x0, y0, x1, y1, from horizontal bands grown to their full height."""
    x1, y1, x2, y2 = edges.T
    levels = np.unique(np.round(np.concatenate([y1, y2]), 5))
    levels = levels[np.concatenate([[True], np.diff(levels) > SAME])]
    sloped = np.any((np.abs(x1 - x2) > SAME) & (np.abs(y1 - y2) > SAME))
    if sloped:
        levels = np.unique(np.concatenate(
            [levels[[0, -1]], np.linspace(levels[0], levels[-1], BANDS + 1)]
        ))  # fmt: skip
    bands = []
    for low, high in itertools.pairwise(levels):
        lo, hi = np.minimum(y1, y2), np.maximum(y1, y2)
        crossing = np.nonzero((lo < high - SAME) & (hi > low + SAME) & (hi - lo > SAME))[0]
        ends = []
        for k in crossing:
            t = (np.clip([low, high], lo[k], hi[k]) - y1[k]) / (y2[k] - y1[k])
            at = x1[k] + t * (x2[k] - x1[k])
            ends.append((at.min(), at.max()))
        if sloped:
            # Hole edges and notches inside a sloped band are filled in, never left out.
            bands.append([(min(e[0] for e in ends), max(e[1] for e in ends))] if ends else [])
            continue
        ends.sort()
        bands.append([(a[0], b[1]) for a, b in zip(ends[::2], ends[1::2], strict=False)])
    out = []
    for n, band in enumerate(bands):
        for a, b in band:
            first = last = n
            while first and _holds(bands[first - 1], a, b):
                first -= 1
            while last + 1 < len(bands) and _holds(bands[last + 1], a, b):
                last += 1
            out.append(np.array([a, levels[first], b, levels[last + 1]]))
    return out


def _holds(band: list[tuple[float, float]], a: float, b: float) -> bool:
    return any(lo <= a + SAME and hi >= b - SAME for lo, hi in band)
