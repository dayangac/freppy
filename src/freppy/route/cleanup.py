from __future__ import annotations

import itertools
import math
from collections.abc import Collection

import numpy as np

from ..machine.shapes import Shape, close_pairs, edges_of, groups, segment_distance
from ..models import Track, Via
from .negotiate import Negotiator, NetJob, Rules, fit, net_ids
from .search import Budget

Point = tuple[float, float]
# Corners looked ahead when straightening.
REACH = 10


class Copper:
    """Exact copper on the board, for asking how much room a segment has."""

    def __init__(self, rows: list[tuple], layers: int) -> None:
        size = max(1024, len(rows) * 2)
        self.data = np.zeros((size, 5))
        self.net = np.full(size, -1)
        self.on = np.zeros((size, layers), bool)
        self.count = 0
        for segment, radius, net, on in rows:
            self.add(segment, radius, net, on)

    @classmethod
    def of(cls, shapes: list[Shape], ids: list[int], edges, stack: list[str], rules: Rules):
        rows = [
            (edge, fit(s, rules).radius, net, [stack.index(k) for k in s.layers if k in stack])
            for s, net in zip(shapes, ids, strict=True)
            for edge in edges_of(s.points)
        ]
        every = list(range(len(stack)))
        rows += [(tuple(e), rules.edge - rules.gap, -2, every) for e in edges]
        return cls(rows, len(stack))

    def add(self, segment, radius: float, net: int, on: list[int]) -> int:
        if self.count == len(self.data):
            self.data = np.concatenate([self.data, np.zeros_like(self.data)])
            self.net = np.concatenate([self.net, np.full_like(self.net, -1)])
            self.on = np.concatenate([self.on, np.zeros_like(self.on)])
        i = self.count
        self.count += 1
        self.data[i] = (*segment, radius)
        self.net[i] = net
        self.on[i, on] = True
        return i

    def drop(self, i: int) -> None:
        self.on[i] = False

    def room(self, a: Point, b: Point, layer: int, net: int) -> float:
        """Distance from the centre line to the nearest foreign copper."""
        n = self.count
        d = self.data[:n]
        lo_x, hi_x = min(a[0], b[0]) - 3, max(a[0], b[0]) + 3
        lo_y, hi_y = min(a[1], b[1]) - 3, max(a[1], b[1]) + 3
        near = (
            self.on[:n, layer]
            & (self.net[:n] != net)
            & (np.minimum(d[:, 0], d[:, 2]) - d[:, 4] < hi_x)
            & (np.maximum(d[:, 0], d[:, 2]) + d[:, 4] > lo_x)
            & (np.minimum(d[:, 1], d[:, 3]) - d[:, 4] < hi_y)
            & (np.maximum(d[:, 1], d[:, 3]) + d[:, 4] > lo_y)
        )
        rows = d[near]
        if not len(rows):
            return 3.0
        own = np.broadcast_to(np.array([*a, *b]), (len(rows), 4))
        return float((segment_distance(own, rows[:, :4]) - rows[:, 4]).min())


def _length(points: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in itertools.pairwise(points))


def _bends(a: Point, b: Point) -> list[list[Point]]:
    """The one or two ways to join points with a straight and a 45-degree piece."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    m = min(abs(dx), abs(dy))
    if m < 1e-6 or abs(abs(dx) - abs(dy)) < 1e-6:
        return [[a, b]]
    sx, sy = math.copysign(m, dx), math.copysign(m, dy)
    return [[a, (a[0] + sx, a[1] + sy), b], [a, (b[0] - sx, b[1] - sy), b]]


def _folds(points: list[Point]) -> bool:
    """True when a path turns by more than 90 degrees."""
    return any(
        (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < -1e-9
        for a, b, c in zip(points, points[1:], points[2:], strict=False)
    )


def merge(points: list[Point]) -> list[Point]:
    kept: list[Point] = []
    for p in points:
        if kept and math.dist(kept[-1], p) < 1e-6:
            continue
        while len(kept) > 1:
            (ax, ay), (bx, by) = kept[-2], kept[-1]
            cross = (bx - ax) * (p[1] - by) - (by - ay) * (p[0] - bx)
            ahead = (bx - ax) * (p[0] - bx) + (by - ay) * (p[1] - by)
            if abs(cross) > 1e-7 or ahead < 0:
                break
            kept.pop()
        kept.append(p)
    return kept


def straighten(points: list[Point], clear) -> list[Point]:
    """Replace stretches with a straight and a 45-degree piece wherever that is legal."""
    points = merge(points)
    for _ in range(3):
        before = points
        i = 0
        while i < len(points) - 1:
            for j in range(min(len(points) - 1, i + REACH), i, -1):
                old = points[i : j + 1]
                slack = 0.0 if j > i + 1 else 0.2
                fresh = None
                for bend in _bends(points[i], points[j]):
                    if len(bend) >= len(old) and j > i + 1 and len(old) <= 3:
                        continue
                    if _length(bend) > _length(old) + slack + 1e-6:
                        continue
                    if _folds([*points[max(0, i - 1) : i], *bend, *points[j + 1 : j + 2]]):
                        continue
                    if all(clear(a, b) for a, b in itertools.pairwise(bend)):
                        fresh = bend
                        break
                if fresh:
                    if len(fresh) != len(old) or j > i + 1:
                        points = points[:i] + fresh + points[j + 1 :]
                    break
            i += 1
        points = merge(points)
        if points == before:
            break
    return points


def _round(p: Point) -> Point:
    return round(p[0], 6), round(p[1], 6)


def lay_copper(
    plan: Negotiator,
    jobs: list[NetJob],
    shapes: list[Shape],
    ids: list[int],
    edges: np.ndarray,
    stack: list[str],
    rules: Rules,
    widths: dict[str, float],
    budget: Budget,
) -> tuple[list[Track], list[Via]]:
    """Turn grid paths into tracks: snapped to pads, straightened, supplies widened."""
    n = plan.n
    every = list(range(len(stack)))
    copper = Copper.of(shapes, ids, edges, stack, rules)

    runs = []
    vias: dict[tuple[int, int], Via] = {}
    for job in jobs:
        joints = {link.cells[-1] for link in job.links if link.end is None}
        joints |= {link.cells[0] for link in job.links if link.start is None}
        for link in job.links:
            cells, k = link.cells, 0
            while k < len(cells):
                stop = k
                while stop + 1 < len(cells) and abs(cells[stop + 1] - cells[stop]) != n:
                    stop += 1
                    if cells[stop] in joints:
                        break
                points = [plan.grid.point(c % n) for c in cells[k : stop + 1]]
                if k == 0 and link.start is not None:
                    points.insert(0, _round(link.start))
                if stop == len(cells) - 1 and link.end is not None:
                    points.append(_round(link.end))
                layer = plan.pick[cells[k] // n]
                points = merge(points)
                if len(points) > 1:
                    held = [
                        copper.add((*a, *b), rules.width / 2, job.id, [layer])
                        for a, b in itertools.pairwise(points)
                    ]
                    runs.append([job, layer, points, held])
                if stop + 1 < len(cells) and abs(cells[stop + 1] - cells[stop]) == n:
                    cell = cells[stop] % n
                    if (job.id, cell) not in vias:
                        x, y = plan.grid.point(cell)
                        copper.add((x, y, x, y), rules.via_size / 2, job.id, every)
                        vias[job.id, cell] = Via(
                            net=job.name, x=x, y=y, size=rules.via_size, drill=rules.via_drill,
                            layers=[stack[0], stack[-1]],
                        )  # fmt: skip
                    k = stop + 1
                elif stop == k:
                    break
                else:
                    k = stop
                    if k == len(cells) - 1:
                        break

    need = rules.width / 2 + rules.gap - 1e-6
    for run in runs:
        job, layer, points, held = run

        def clear(a, b, layer=layer, net=job.id):
            return copper.room(a, b, layer, net) >= need

        if budget.on_time():
            points = straighten(points, clear)
        points = [_round(p) for p in points]
        for i in held:
            copper.drop(i)
        run[2] = points
        run[3] = [
            copper.add((*a, *b), rules.width / 2, job.id, [layer])
            for a, b in itertools.pairwise(points)
        ]

    tracks = []
    for job, layer, points, held in runs:
        target = widths.get(job.name, rules.width)
        for (a, b), i in zip(itertools.pairwise(points), held, strict=True):
            width = rules.width
            if target > width:
                room = 2 * (copper.room(a, b, layer, job.id) - rules.gap)
                width = max(width, math.floor(min(target, room) / 0.05 + 1e-6) * 0.05)
                copper.data[i, 4] = width / 2
            tracks.append(
                Track(net=job.name, x1=a[0], y1=a[1], x2=b[0], y2=b[1],
                      width=round(width, 4), layer=stack[layer])
            )  # fmt: skip
    return tracks, list(vias.values())


def _nearest(p: Point, shape: Shape) -> Point:
    """The point of the shape's border nearest to `p`."""
    best, found = math.inf, shape.at
    for ax, ay, bx, by in edges_of(shape.points):
        dx, dy = bx - ax, by - ay
        size = dx * dx + dy * dy
        t = min(1, max(0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / size)) if size else 0
        q = ax + t * dx, ay + t * dy
        if math.dist(p, q) < best:
            best, found = math.dist(p, q), q
    return found


def join_close_pads(
    shapes: list[Shape],
    planes: list[Shape],
    nets: Collection[str] | None,
    layers: list[str],
    edges: np.ndarray,
    stack: list[str],
    rules: list[Rules],
    tied: dict,
) -> list[Track]:
    """Straight tracks between pads of one net that no other track could pass between.

    They run from the exact middle of a pad, which the grid may miss on a fine pitch.
    """
    ids = net_ids(shapes)
    limit = max(r.width + 2 * r.gap for r in rules)
    group = dict(enumerate(groups([*shapes, *planes], tied)))
    pads = [
        i
        for i, s in enumerate(shapes)
        if s.kind == "pad" and s.net and (nets is None or s.net in nets)
    ]
    pairs = close_pairs([shapes[i] for i in pads], limit, lambda a, b: a.net == b.net)
    pairs = [(d, pads[i], pads[j]) for i, j, d in pairs if group[pads[i]] != group[pads[j]]]
    if not pairs:
        return []
    fields = [(r, Copper.of(shapes, ids, edges, stack, r)) for r in rules]
    tracks = []
    for gap, i, j in sorted(pairs):
        a, b = shapes[i], shapes[j]
        shared = [k for k in layers if k in a.layers and k in b.layers]
        if group[i] == group[j] or not shared or gap <= 0:
            continue
        found = None
        for (r, copper), layer in itertools.product(fields, shared):
            if gap >= r.width + 2 * r.gap:
                continue
            for one, two in ((a, b), (b, a), (a, None)):
                start, end = one.at, b.at
                if two is not None:
                    end = _nearest(start, two)
                    size = math.dist(start, end) or 1
                    # Far enough in to overlap with the full width of the track.
                    into = 1 + min(r.width / 2, 0.45 * min(_sides(two))) / size
                    end = tuple(s + into * (e - s) for s, e in zip(start, end, strict=True))
                start, end = _round(start), _round(end)
                if copper.room(start, end, stack.index(layer), ids[i]) >= r.width / 2 + r.gap - 1e-6:
                    found = Track(net=a.net, x1=start[0], y1=start[1], x2=end[0], y2=end[1],
                                  width=r.width, layer=layer)  # fmt: skip
                    break
            if found:
                break
        if found:
            tracks.append(found)
            old, new = group[i], group[j]
            group = {k: new if g == old else g for k, g in group.items()}
            for _, copper in fields:
                copper.add((found.x1, found.y1, found.x2, found.y2), found.width / 2, ids[i],
                           [stack.index(found.layer)])  # fmt: skip
    return tracks


def _sides(shape: Shape) -> tuple[float, float]:
    x0, y0, x1, y1 = shape.box
    return x1 - x0, y1 - y0


__all__ = ["join_close_pads", "lay_copper", "merge", "straighten"]
