from __future__ import annotations

import itertools
import math

import numpy as np

from ..ingest.geometry import cut_holes
from ..machine.shapes import Shape, edges_of

STEP = 0.1
# What the exporter writes into a zone: thinnest copper, thermal gap and spoke width.
THIN, RELIEF, SPOKE = 0.2, 0.3, 0.3
FAR = 9.0


class Grid:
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


def pieces_of(free: np.ndarray) -> np.ndarray:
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


def spokes(grid: Grid, pieces: np.ndarray, shape: Shape, turn: float) -> list[int]:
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


def ring(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def area_of(loop: list[tuple[float, float]]) -> float:
    """Positive for an outer loop of `cut_out`, negative for a hole."""
    return sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(loop, [*loop[1:], loop[0]], strict=True)
    ) / 2


def _inside(point: tuple[float, float], loop: list[tuple[float, float]]) -> bool:
    x, y = point
    hit = False
    for (ax, ay), (bx, by) in zip(loop, [*loop[1:], loop[0]], strict=True):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def cut_out(
    frame: tuple[float, float, float, float], cuts: list[tuple[float, float, float, float]]
) -> list[list[tuple[float, float]]]:
    """The rectangle `frame` without the rectangles `cuts`, as polygons with holes slit open."""
    x0, y0, x1, y1 = frame
    xs = sorted({x0, x1, *(min(max(x, x0), x1) for c in cuts for x in (c[0], c[2]))})
    ys = sorted({y0, y1, *(min(max(y, y0), y1) for c in cuts for y in (c[1], c[3]))})
    edges = set()
    for ax, bx in itertools.pairwise(xs):
        for ay, by in itertools.pairwise(ys):
            x, y = (ax + bx) / 2, (ay + by) / 2
            if any(c[0] < x < c[2] and c[1] < y < c[3] for c in cuts):
                continue
            corners = ring(ax, ay, bx, by)
            for edge in zip(corners, [*corners[1:], corners[0]], strict=True):
                if edge[::-1] in edges:
                    edges.remove(edge[::-1])
                else:
                    edges.add(edge)
    after: dict[tuple, list] = {}
    for a, b in sorted(edges):
        after.setdefault(a, []).append(b)
    loops = []
    while after:
        start = min(after)
        loop, here, way = [], start, None
        while True:
            options = after[here]
            # Where two corners touch, turning right keeps each piece its own loop.
            there = next((p for p in options if way and _way(here, p) == (-way[1], way[0])), options[0])
            options.remove(there)
            if not options:
                del after[here]
            if _way(here, there) != way:
                loop.append(here)
            here, way = there, _way(here, there)
            if here == start:
                break
        if len(loop) > 2 and _way(loop[-1], start) == _way(start, loop[1]):
            loop = loop[1:]
        loops.append(loop)
    outer = [p for p in loops if area_of(p) > 0]
    holes = [p for p in loops if area_of(p) < 0]
    return [cut_holes(p, [h for h in holes if _inside(h[0], p)]) for p in outer]


def _way(a: tuple[float, float], b: tuple[float, float]) -> tuple[int, int]:
    return (b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1])
