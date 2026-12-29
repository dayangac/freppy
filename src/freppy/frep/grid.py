from __future__ import annotations

import numpy as np

from .nodes import Bounds, Node

MAX_SAMPLES = 100_000_000


def axes(bounds: Bounds, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Cell centres covering `bounds`."""
    x0, y0, x1, y1 = bounds
    if not step > 0:
        raise ValueError("step must be greater than zero")
    nx, ny = (max(1, int(np.ceil((hi - lo) / step - 1e-9))) for lo, hi in ((x0, x1), (y0, y1)))
    if nx * ny > MAX_SAMPLES:
        raise ValueError(f"{nx} x {ny} samples is too many; use a coarser step")
    return x0 + (np.arange(nx) + 0.5) * step, y0 + (np.arange(ny) + 0.5) * step


def contours(
    node: Node, step: float = 0.05, level: float = 0.0, bounds: Bounds | None = None
) -> list[np.ndarray]:
    """Closed loops where the field equals `level`, as (n, 2) arrays without a repeated end.

    Vertices are pulled onto the curve with the gradient, but sharp corners are cut by up to
    `step` and features thinner than `step` can vanish. Outer loops and holes wind oppositely.
    """
    x0, y0, x1, y1 = bounds or node.bounds()
    pad = max(level, 0.0) + 2 * step
    xs, ys = axes((x0 - pad, y0 - pad, x1 + pad, y1 + pad), step)
    gx, gy = np.meshgrid(xs, ys)
    v = node.distance(gx, gy) - level
    v[[0, -1], :] = np.maximum(v[[0, -1], :], 1e-9)
    v[:, [0, -1]] = np.maximum(v[:, [0, -1]], 1e-9)
    ny, nx = v.shape
    inside = v < 0

    # Edge ids: horizontal edges first, then vertical ones.
    row, col = np.indices((ny - 1, nx - 1))
    bottom = row * nx + col
    top = bottom + nx
    left = ny * nx + row * nx + col
    right = left + 1
    code = inside[:-1, :-1] * 1 + inside[:-1, 1:] * 2 + inside[1:, 1:] * 4 + inside[1:, :-1] * 8
    centre = np.zeros_like(code, bool)
    saddle = (code == 5) | (code == 10)
    if saddle.any():
        r, c = np.nonzero(saddle)
        centre[r, c] = node.distance(xs[c] + step / 2, ys[r] + step / 2) < level

    # Directed so the inside is always on the same hand.
    table = {
        1: [(left, bottom)], 2: [(bottom, right)], 3: [(left, right)], 4: [(right, top)],
        6: [(bottom, top)], 7: [(left, top)], 8: [(top, left)], 9: [(top, bottom)],
        11: [(top, right)], 12: [(right, left)], 13: [(right, bottom)], 14: [(bottom, left)],
    }  # fmt: skip
    follow: dict[int, int] = {}

    def add(mask, pairs):
        for a, b in pairs:
            follow.update(zip(a[mask].tolist(), b[mask].tolist(), strict=True))

    for k, pairs in table.items():
        add(code == k, pairs)
    add((code == 5) & centre, [(left, top), (right, bottom)])
    add((code == 5) & ~centre, [(left, bottom), (right, top)])
    add((code == 10) & centre, [(bottom, left), (top, right)])
    add((code == 10) & ~centre, [(bottom, right), (top, left)])

    loops = []
    while follow:
        start, at = follow.popitem()
        loop = [start]
        while at != start:
            loop.append(at)
            at = follow.pop(at)
        ids = np.array(loop)
        upright = ids >= ny * nx
        flat = np.where(upright, ids - ny * nx, ids)
        r, c = np.divmod(flat, nx)
        r2, c2 = r + upright, c + ~upright
        va, vb = v[r, c], v[r2, c2]
        t = va / (va - vb)
        px = xs[c] + t * (xs[c2] - xs[c])
        py = ys[r] + t * (ys[r2] - ys[r])
        for _ in range(3):
            d, ux, uy = node.gradient(px, py)
            move = np.clip(d - level, -step, step)
            px, py = px - move * ux, py - move * uy
        loops.append(np.stack([px, py], axis=1))
    return loops
