from __future__ import annotations

from dataclasses import dataclass

import numpy as np

EPS = 1e-12


@dataclass(frozen=True)
class Boxes:
    """Rounded, rotated boxes as arrays. Circles, tracks and pads are all special cases.

    `u, v` is the unit vector of the local x axis, `a, b` the half extents of the core, and
    `r` the radius added around it. Fields broadcast, so any leading shape works.
    """

    x: np.ndarray
    y: np.ndarray
    u: np.ndarray
    v: np.ndarray
    a: np.ndarray
    b: np.ndarray
    r: np.ndarray

    @staticmethod
    def of(rows) -> Boxes:
        table = np.asarray(rows, dtype=float).reshape(-1, 7)
        return Boxes(*table.T)

    def __len__(self) -> int:
        return len(self.x)

    def __getitem__(self, index) -> Boxes:
        return Boxes(*(getattr(self, k)[index] for k in "xyuvabr"))

    def bounds(self) -> np.ndarray:
        ex = np.abs(self.u) * self.a + np.abs(self.v) * self.b + self.r
        ey = np.abs(self.v) * self.a + np.abs(self.u) * self.b + self.r
        return np.stack([self.x - ex, self.y - ey, self.x + ex, self.y + ey], axis=-1)

    def corners(self) -> tuple[np.ndarray, np.ndarray]:
        sa = np.array([-1.0, 1.0, 1.0, -1.0])
        sb = np.array([-1.0, -1.0, 1.0, 1.0])
        p = self.a[..., None] * sa
        q = self.b[..., None] * sb
        u, v = self.u[..., None], self.v[..., None]
        return self.x[..., None] + u * p - v * q, self.y[..., None] + v * p + u * q

    def distance(self, px, py) -> np.ndarray:
        dx, dy = px - self.x, py - self.y
        qx = np.abs(dx * self.u + dy * self.v) - self.a
        qy = np.abs(dy * self.u - dx * self.v) - self.b
        outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
        return outside + np.minimum(np.maximum(qx, qy), 0) - self.r

    def gradient(self, px, py) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        dx, dy = px - self.x, py - self.y
        lx = dx * self.u + dy * self.v
        ly = dy * self.u - dx * self.v
        qx, qy = np.abs(lx) - self.a, np.abs(ly) - self.b
        mx, my = np.maximum(qx, 0), np.maximum(qy, 0)
        out = np.hypot(mx, my)
        inside = out < EPS
        safe = np.where(inside, 1.0, out)
        sx, sy = np.where(lx < 0, -1.0, 1.0), np.where(ly < 0, -1.0, 1.0)
        along_x = qx > qy
        gx = np.where(inside, np.where(along_x, 1.0, 0.0), mx / safe) * sx
        gy = np.where(inside, np.where(along_x, 0.0, 1.0), my / safe) * sy
        d = out + np.minimum(np.maximum(qx, qy), 0) - self.r
        return d, gx * self.u - gy * self.v, gx * self.v + gy * self.u


@dataclass(frozen=True)
class Gap:
    """Signed gap between box pairs: `(nx, ny)` points from A to B, `(x, y)` is the site."""

    value: np.ndarray
    nx: np.ndarray
    ny: np.ndarray
    x: np.ndarray
    y: np.ndarray


def _core(box: Boxes) -> Boxes:
    return Boxes(box.x, box.y, box.u, box.v, box.a, box.b, np.zeros_like(box.r))


def _vertices_in(box: Boxes, other: Boxes):
    cx, cy = other.corners()
    each = Boxes(*(np.asarray(getattr(box, k))[..., None] for k in "xyuvabr"))
    d, gx, gy = each.gradient(cx, cy)
    if d.ndim == 2:
        # Much cheaper than take_along_axis on the solver's many small arrays.
        row, best = np.arange(len(d)), d.argmin(axis=-1)
        return tuple(t[row, best] for t in (d, gx, gy, cx, cy))
    best = np.argmin(d, axis=-1)[..., None]
    return tuple(np.take_along_axis(t, best, axis=-1)[..., 0] for t in (d, gx, gy, cx, cy))


def _axes_of(box: Boxes, other: Boxes):
    """Largest separation of `other` from the faces of `box`; positive proves disjoint cores."""
    dx, dy = other.x - box.x, other.y - box.y
    best = None
    for ax, ay, half in ((box.u, box.v, box.a), (-box.v, box.u, box.b)):
        t = dx * ax + dy * ay
        s = np.where(t < 0, -1.0, 1.0)
        nx, ny = ax * s, ay * s
        pu, pv = nx * other.u + ny * other.v, ny * other.u - nx * other.v
        sep = np.abs(t) - half - np.abs(pu) * other.a - np.abs(pv) * other.b
        lx, ly = -np.sign(pu) * other.a, -np.sign(pv) * other.b
        wx = other.x + other.u * lx - other.v * ly
        wy = other.y + other.v * lx + other.u * ly
        cand = (sep, nx, ny, wx, wy)
        if best is None:
            best = cand
        else:
            take = sep > best[0]
            best = tuple(np.where(take, c, p) for c, p in zip(cand, best, strict=True))
    return best


def gap(one: Boxes, two: Boxes) -> Gap:
    """Exact signed gap, elementwise. Negative values are the penetration depth.

    Disjoint convex cores are always closest at a vertex of one of them, so sampling each
    core's field at the other's vertices gives the exact minimum of `a + b`.
    """
    a, b = _core(one), _core(two)
    d1, g1x, g1y, p1x, p1y = _vertices_in(a, b)
    d2, g2x, g2y, p2x, p2y = _vertices_in(b, a)
    first = d1 <= d2
    d = np.where(first, d1, d2)
    nx, ny = np.where(first, g1x, -g2x), np.where(first, g1y, -g2y)
    wx, wy = np.where(first, p1x, p2x), np.where(first, p1y, p2y)

    s1, m1x, m1y, q1x, q1y = _axes_of(a, b)
    s2, m2x, m2y, q2x, q2y = _axes_of(b, a)
    first = s1 >= s2
    s = np.where(first, s1, s2)
    hit = (s <= EPS) | (d <= EPS)
    d = np.where(hit, np.minimum(s, 0), d)
    nx = np.where(hit, np.where(first, m1x, -m2x), nx)
    ny = np.where(hit, np.where(first, m1y, -m2y), ny)
    wx = np.where(hit, np.where(first, q1x, q2x), wx)
    wy = np.where(hit, np.where(first, q1y, q2y), wy)

    # Move the witness from whichever core it sits on to the middle of the gap.
    da = a.distance(wx, wy)
    db = b.distance(wx, wy)
    on_b = db <= da
    shift = np.where(on_b, -(two.r + (d - one.r - two.r) / 2), one.r + (d - one.r - two.r) / 2)
    shift = np.where(hit, 0.0, shift)
    return Gap(d - one.r - two.r, nx, ny, wx + nx * shift, wy + ny * shift)


def gap_value(one: Boxes, two: Boxes) -> np.ndarray:
    """`gap(one, two).value` without the normal and the site, in about a third of the time."""
    near = [
        Boxes(*(getattr(a, k)[..., None] for k in "xyuvab"), 0.0).distance(*b.corners()).min(-1)
        for a, b in ((one, two), (two, one))
    ]
    dx, dy = two.x - one.x, two.y - one.y
    c = np.abs(one.u * two.u + one.v * two.v)
    s = np.abs(one.u * two.v - one.v * two.u)
    apart = np.maximum(
        np.maximum(
            np.abs(dx * one.u + dy * one.v) - one.a - c * two.a - s * two.b,
            np.abs(dy * one.u - dx * one.v) - one.b - s * two.a - c * two.b,
        ),
        np.maximum(
            np.abs(dx * two.u + dy * two.v) - two.a - c * one.a - s * one.b,
            np.abs(dy * two.u - dx * two.v) - two.b - s * one.a - c * one.b,
        ),
    )
    d = np.minimum(*near)
    touch = (apart <= EPS) | (d <= EPS)
    return np.where(touch, np.minimum(apart, 0), d) - one.r - two.r


def close_pairs(bounds: np.ndarray, reach: float, other: np.ndarray | None = None):
    """Index pairs whose bounding boxes come within `reach`, by an x sweep in y bands."""
    same = other is None
    other = bounds if same else other
    if not len(bounds) or not len(other):
        return np.empty(0, int), np.empty(0, int)
    if not same:
        # Sweep the merged set, then keep the pairs that cross between the two.
        i, j = close_pairs(np.concatenate([bounds, other]), reach)
        n = len(bounds)
        lo, hi = np.minimum(i, j), np.maximum(i, j)
        keep = (lo < n) & (hi >= n)
        return lo[keep], hi[keep] - n
    low, high = bounds[:, 1] - reach, bounds[:, 3] + reach
    bands = max(1, min(int(len(bounds) ** 0.5 / 4), 1000))
    height = max((high.max() - low.min()) / bands, 1e-9)
    first = ((low - low.min()) / height).astype(int)
    count = ((high - low.min()) / height).astype(int) - first + 1
    who = np.repeat(np.arange(len(bounds)), count)
    band = first[who] + np.arange(len(who)) - np.repeat(np.cumsum(count) - count, count)
    order = np.lexsort((bounds[who, 0], band))
    who, band = who[order], band[order]
    box = bounds[who]
    left = box[:, 0].min()
    width = box[:, 2].max() - left + reach + 1
    start = band * width + box[:, 0] - left
    last = np.searchsorted(start, band * width + box[:, 2] - left + reach + 1e-9, side="right")
    count = np.maximum(last - np.arange(len(box)) - 1, 0)
    ones, twos = [], []
    at = 0
    total = np.cumsum(count)
    while at < len(box):
        base = total[at - 1] if at else 0
        stop = max(int(np.searchsorted(total, base + 4_000_000, side="right")), at + 1)
        n = count[at:stop]
        i = np.repeat(np.arange(at, stop), n)
        j = i + 1 + np.arange(len(i)) - np.repeat(np.cumsum(n) - n, n)
        ok = (box[i, 1] <= box[j, 3] + reach) & (box[j, 1] <= box[i, 3] + reach)
        i, j = who[i[ok]], who[j[ok]]
        # A pair that shares several bands counts in the first one only.
        ok = band[at:stop].repeat(n)[ok] == np.maximum(first[i], first[j])
        ones.append(i[ok])
        twos.append(j[ok])
        at = stop
    return np.concatenate(ones), np.concatenate(twos)
