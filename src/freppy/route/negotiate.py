from __future__ import annotations

import itertools
import math
import random
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from ..machine.shapes import Shape, groups, outline_edges
from ..models import Board
from .field import Clearance, Grid, cells_inside, edge_field, shape_distance
from .search import ROOT2, Budget, OutOfWork, find_path, moves

# KiCad's default between two drilled holes.
HOLE_TO_HOLE = 0.25
VIA_COST_MM = 2.5
SOFT_MM = 0.3
# Above 1 the search is greedier: much faster, paths slightly longer.
WEIGHT = 1.6
PRESSURE = (0.6, 1.5, 1000)
GRUDGE = 0.5
REPAIRS = 60

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Rules:
    width: float
    gap: float
    via_size: float
    via_drill: float
    edge: float
    hole_gap: float
    # Room beyond `gap` that single pads ask for, by part and pin, or whole nets, as ("", net).
    own_gaps: Mapping[tuple[str, str], float] = field(default_factory=dict)


@dataclass
class Link:
    """One routed connection: grid cells plus the exact points its ends snap to."""

    cells: list[int]
    start: tuple[float, float] | None
    end: tuple[float, float] | None
    # Cell of the plane that the last via lands on, counted as in `Island.area`.
    plane: int | None = None


@dataclass
class Island:
    cells: dict[int, tuple[float, float]]
    centre: tuple[float, float]
    label: str = ""
    # Pours of the net: one map per routing layer, then one for all planes between them.
    area: np.ndarray | None = None

    def holds(self, link: Link) -> bool:
        if any(c in self.cells for c in link.cells):
            return True
        if self.area is None:
            return False
        ends = link.cells if link.plane is None else [*link.cells, link.plane]
        return bool(self.area[ends].any())


@dataclass
class NetJob:
    name: str
    id: int
    islands: list[Island]
    span: float
    links: list[Link] = field(default_factory=list)
    crowded: list[Link] = field(default_factory=list)
    failed: int = 0
    track_stamp: np.ndarray | None = None
    via_stamp: np.ndarray | None = None
    used: np.ndarray | None = None
    used_vias: np.ndarray | None = None


def net_ids(shapes: list[Shape]) -> list[int]:
    """A number per net; copper without a net gets its own, shared only by one pin's pads."""
    seen: dict[object, int] = {}
    return [
        seen.setdefault(
            s.net if s.net is not None else (s.kind, s.ref, s.pin or s.index), len(seen)
        )
        for s in shapes
    ]


def _both(one: np.ndarray | None, two: np.ndarray | None) -> np.ndarray | None:
    if one is None or two is None:
        return two if one is None else one
    return one | two


def fit(shape: Shape, rules: Rules) -> Shape:
    """Resize what needs a wider or narrower gap than copper, so one gap suits every shape."""
    if shape.kind == "keepout":
        return replace(shape, radius=-rules.gap)
    if rules.own_gaps and shape.kind != "hole":
        own = rules.own_gaps.get((shape.ref, shape.pin)) if shape.kind == "pad" else None
        own = rules.own_gaps.get(("", shape.net), 0) if own is None else own
        if own > rules.gap:
            return replace(shape, radius=shape.radius + own - rules.gap)
    if shape.kind == "hole" and rules.hole_gap > rules.gap:
        return replace(shape, radius=shape.radius + rules.hole_gap - rules.gap)
    return shape


class Negotiator:
    """Routes every net over a shared grid until no two nets want the same space."""

    def __init__(
        self,
        board: Board,
        shapes: list[Shape],
        stack: list[str],
        layers: list[str],
        rules: Rules,
        step: float,
        rng: random.Random,
        budget: Budget,
        bias: float = 1.0,
        nets: Collection[str] | None = None,
        window: Box | None = None,
        planes: Sequence[Shape] = (),
        ties: dict | None = None,
        via_mm: float = VIA_COST_MM,
        weight: float = WEIGHT,
        joints: int = 2,
    ) -> None:
        self.rules, self.rng, self.budget = rules, rng, budget
        self.layers = layers
        self.weight = weight
        # Only this many layers can be joined anywhere; a wire has no copper between its ends.
        self.joints = joints
        edges = outline_edges(board)
        if len(edges):
            box = (edges[:, [0, 2]].min(), edges[:, [1, 3]].min(),
                   edges[:, [0, 2]].max(), edges[:, [1, 3]].max())  # fmt: skip
        else:
            boxes = np.array([s.box for s in shapes])
            box = (*(boxes[:, :2].min(0) - 5), *(boxes[:, 2:].max(0) + 5))
        if window:
            box = (*map(max, box[:2], window[:2]), *map(min, box[2:], window[2:]))

        # Two points clear of a corner can have a midpoint that is not; the radii allow for it.
        half_step = step / ROOT2

        def safe(r: float) -> float:
            return math.hypot(r, half_step)

        r_track = safe(rules.width / 2 + rules.gap)
        r_via = safe(rules.via_size / 2 + rules.gap)
        reach = max(r_track + SOFT_MM, r_via) + step
        self.grid = grid = Grid(box, step, math.ceil(reach / step) + 2)
        self.n = grid.n
        field_ = Clearance(grid, len(stack), reach)
        ids = net_ids(shapes)
        pads = Clearance(grid, 1, rules.via_size)
        for shape, net in zip(shapes, ids, strict=True):
            on = [k for k, name in enumerate(stack) if name in shape.layers]
            field_.add(fit(shape, rules), on, net)
            if shape.kind == "pad":
                pads.add(shape, [0], net)
        self.field = field_
        self.pick = [stack.index(name) for name in layers]
        r_track_edge, r_via_edge = rules.edge + rules.width / 2, rules.edge + rules.via_size / 2
        rim = np.zeros((grid.h, grid.w), bool)
        b = grid.border - 1
        rim[b:-b, b:-b] = True
        self.loose_edge = None
        if len(edges):
            edge = edge_field(grid, edges, max(r_track_edge, r_via_edge) + step)
            self.loose_edge = [rim & (edge >= r - half_step) for r in (r_track_edge, r_via_edge)]
            self.track_room = rim & (edge >= safe(r_track_edge))
            self.via_room = rim & (edge >= safe(r_via_edge))
        else:
            self.track_room = self.via_room = rim
        self.via_room = self.via_room & (pads.first[0] >= rules.via_size / 2)
        self.r_track, self.r_via = r_track, r_via

        near = rules.width + rules.gap
        cross = rules.width / 2 + rules.via_size / 2 + rules.gap
        vias = max(rules.via_size + rules.gap, rules.via_drill + HOLE_TO_HOLE)
        self.track_on_track = [self._stamp(near, d) for d in range(5)]
        self.track_on_via = [self._stamp(cross, d) for d in range(5)]
        self.via_on_track = self._stamp(cross, 4)
        self.via_on_via = self._stamp(vias, 4)

        size = self.n * len(layers)
        self.busy = np.zeros(size, np.int16)
        self.via_busy = np.zeros(self.n, np.int16)
        self.history = np.zeros(size, np.float32)
        self.via_history = np.zeros(self.n, np.float32)
        self.via_cost = via_mm / step
        across, down = moves(grid.w, 1, bias), moves(grid.w, bias, 1)
        self.tables = (across, down) if len(layers) == 2 else (moves(grid.w),) * 2
        self.jobs = self._jobs([*shapes, *planes], ids, nets, ties)

    def _stamp(self, radius: float, direction: int) -> np.ndarray:
        """Cells nearer than `radius` to a step in one of four directions, or to a point (4)."""
        h, w = self.grid.step, self.grid.w
        k = math.ceil(radius / h) + 1
        dy, dx = np.mgrid[-k : k + 1, -k : k + 1]
        end = [(1, 0), (1, 1), (0, 1), (-1, 1), (0, 0)][direction]
        size = end[0] ** 2 + end[1] ** 2
        t = np.clip((dx * end[0] + dy * end[1]) / (size or 1), 0, 1)
        d = np.hypot(dx - t * end[0], dy - t * end[1]) * h
        near = d < radius - 1e-6
        return (dy[near] * w + dx[near]).astype(np.int64)

    def _jobs(self, shapes: list[Shape], ids: list[int], wanted, ties) -> list[NetJob]:
        group = groups(shapes, ties)
        nets: dict[str, dict[int, list[int]]] = {}
        for i, s in enumerate(shapes):
            if s.kind in ("hole", "keepout") or s.net is None:
                continue
            if wanted is None or s.net in wanted:
                nets.setdefault(s.net, {}).setdefault(group[i], []).append(i)
        jobs = []
        for name, parts in nets.items():
            # Loose copper of the net joins in, but is no reason to route by itself.
            if sum(any(shapes[i].kind == "pad" for i in v) for v in parts.values()) < 2:
                continue
            # A piece of a pour that holds nothing needs no link.
            parts = [v for v in parts.values() if any(shapes[i].kind != "fill" for i in v)]
            islands = [self._island([shapes[i] for i in members]) for members in parts]
            at = np.array([i.centre for i in islands])
            span = float(np.ptp(at[:, 0]) + np.ptp(at[:, 1]))
            jobs.append(NetJob(name, ids[parts[0][0]], islands, span))
        return jobs

    def _island(self, members: list[Shape]) -> Island:
        grid, cells, area = self.grid, {}, None
        for shape in sorted(members, key=lambda s: s.kind != "pad"):
            if shape.kind == "fill":
                on = [k for k, name in enumerate(self.layers) if name in shape.layers]
                if len(self.layers) == 2 and shape.layers - set(self.layers):
                    on.append(2)
                if on and area is None:
                    area = np.zeros((len(self.layers) + 1) * self.n, bool)
                inside = cells_inside(grid, shape.points) if on else None
                for k in on:
                    area[k * self.n + inside] = True
                continue
            rows, cols = grid.window(shape.box, 0)
            x, y = np.meshgrid(grid.xs[cols], grid.ys[rows])
            inside = shape_distance(shape, x, y) <= 1e-9
            yy, xx = np.nonzero(inside)
            flat = (yy + rows.start) * grid.w + xx + cols.start
            wide = len(flat) > 0 and (len(shape.points) > 4 or shape.kind == "drawing")
            if not len(flat):
                col = round((shape.at[0] - grid.x0) / grid.step)
                row = round((shape.at[1] - grid.y0) / grid.step)
                if not (0 <= col < grid.w and 0 <= row < grid.h):
                    continue
                flat = np.array([row * grid.w + col])
            for cell in flat.tolist():
                if shape.kind == "track":
                    anchor = self._on_line(shape, cell)
                elif wide:
                    anchor = grid.point(cell)
                else:
                    anchor = shape.at
                for k, name in enumerate(self.layers):
                    if name in shape.layers:
                        cells.setdefault(k * self.n + cell, anchor)
        first = min(members, key=lambda s: s.kind != "pad")
        return Island(cells, first.at, first.label, area)

    def _on_line(self, shape: Shape, cell: int) -> tuple[float, float]:
        x, y = self.grid.point(cell)
        (ax, ay), (bx, by) = shape.points[0], shape.points[-1]
        dx, dy = bx - ax, by - ay
        size = dx * dx + dy * dy
        t = min(1, max(0, ((x - ax) * dx + (y - ay) * dy) / size)) if size else 0
        return ax + t * dx, ay + t * dy

    def _costs(self, job: NetJob, pressure: float, hard: bool):
        others = self.field.to_others(job.id)
        parts = []
        for layer in self.pick:
            d = others[layer]
            soft = np.clip((self.r_track + SOFT_MM - d) * (0.5 / SOFT_MM), 0, 0.5)
            parts.append(np.where((d >= self.r_track) & self.track_room, 1 + soft, np.inf).ravel())
        cost = np.concatenate(parts)
        busy = self.busy
        if hard:
            cost[busy > 0] = np.inf
        else:
            cost = cost * (1 + self.history) * (1 + pressure * busy)
        via = None
        if len(self.layers) == 2:
            room = (others.min(axis=0) >= self.r_via) & self.via_room
            via = np.where(room, self.via_cost, np.inf).ravel()
            if hard:
                via[self.via_busy > 0] = np.inf
            else:
                via = via * (1 + self.via_history) * (1 + pressure * self.via_busy)
            via = via.data
        # Memory views: a search touches few of the cells, so turning them all into a list costs more.
        return cost.data, via

    def _lift(self, job: NetJob) -> None:
        if job.track_stamp is not None:
            self.busy[job.track_stamp] -= 1
            self.via_busy[job.via_stamp] -= 1
            job.track_stamp = None

    def _press(self, job: NetJob) -> None:
        """Mark the space this net's links keep other nets out of."""
        n, w = self.n, self.grid.w
        layer_count = len(self.layers)
        which = {1: 0, w + 1: 1, w: 2, w - 1: 3}
        tracks, vias, used, used_vias = [], [], set(), set()
        steps: list[list[int]] = [[] for _ in range(5)]
        for link in job.links:
            used.update(link.cells)
            for a, b in zip(link.cells, link.cells[1:], strict=False):
                if abs(a - b) == n:
                    used_vias.add(min(a, b))
                    continue
                low = min(a, b)
                steps[which[abs(a - b)]].append(low)
            if len(link.cells) == 1:
                steps[4].append(link.cells[0])
        for d, cells in enumerate(steps):
            if cells:
                base = np.array(cells)[:, None]
                tracks.append((base + self.track_on_track[d]).ravel())
                vias.append((base % n + self.track_on_via[d]).ravel())
        if used_vias:
            base = np.array(sorted(used_vias))[:, None]
            for layer in range(layer_count):
                tracks.append((base + self.via_on_track + layer * n).ravel())
            vias.append((base + self.via_on_via).ravel())
        empty = np.zeros(0, np.int64)
        job.track_stamp = np.unique(np.concatenate(tracks)) if tracks else empty
        job.via_stamp = np.unique(np.concatenate(vias)) if vias else empty
        job.used = np.array(sorted(used), np.int64)
        job.used_vias = np.array(sorted(used_vias), np.int64)
        self.busy[job.track_stamp] += 1
        self.via_busy[job.via_stamp] += 1

    def sealed(self) -> int:
        """Pads this grid and these sizes can never reach, whatever the other nets do."""
        count = 0
        for job in self.jobs:
            others = self.field.to_others(job.id)
            open_ = [(others[k] >= self.r_track) & self.track_room for k in self.pick]
            flat = np.concatenate([o.ravel() for o in open_])
            count += sum(
                island.area is None and not flat[list(island.cells)].any() for island in job.islands
            )
        return count

    def walled_in(self, names: Collection[str]) -> list[tuple[str, str]]:
        """Nets with a pad that no path leaves, even with every other net off the board.

        A legal path is never farther than half a cell diagonal from a grid point, so cells are
        open here when they are that much too close. What stays shut is shut for certain.
        """
        if self.loose_edge is None:
            return []
        slack = self.grid.step / ROOT2 + 1e-6
        near = self.rules.width / 2 + self.rules.gap - slack
        near_via = self.rules.via_size / 2 + self.rules.gap - slack
        w, n = self.grid.w, self.n
        around = [dy * w + dx for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dx or dy]
        found = []
        for job in self.jobs:
            if job.name not in names:
                continue
            others = self.field.to_others(job.id)
            open_ = np.concatenate([(others[k] >= near) & self.loose_edge[0] for k in self.pick])
            free = open_.ravel().tobytes()
            swap = None
            if len(self.pick) == 2:
                swap = ((others.min(axis=0) >= near_via) & self.loose_edge[1]).ravel().tobytes()
            own = [{c + d for c in island.cells for d in (0, *around)} for island in job.islands]
            for k in sorted(range(len(own)), key=lambda k: len(own[k])):
                if job.islands[k].area is not None:
                    continue
                rest = set().union(*(own[j] for j in range(len(own)) if j != k))
                pours = [j.area for j in job.islands if j.area is not None]
                pour = np.logical_or.reduce(pours) if pours else None
                if pour is not None:
                    pour = np.logical_or.reduce([np.roll(pour, d) for d in (0, *around)]).tobytes()
                seen, todo = set(own[k]), deque(own[k])
                met = not rest.isdisjoint(seen)
                while todo and not met:
                    c = todo.popleft()
                    steps = [c + d for d in around]
                    if swap and swap[c % n]:
                        steps.append(c + n if c < n else c - n)
                        met = met or bool(pour and pour[2 * n + c % n])
                    for e in steps:
                        if e in rest or pour and pour[e]:
                            met = True
                        elif e not in seen and 0 <= e < len(free) and free[e]:
                            seen.add(e)
                            todo.append(e)
                self.budget.used += len(seen)
                if not met:
                    found.append((job.name, job.islands[k].label))
                    break
        return found

    def _pieces(self, job: NetJob) -> list[Island]:
        """Each connected piece of the net, given the links it still has."""
        pieces = [replace(island, cells=dict(island.cells)) for island in job.islands]
        for link in job.links:
            met = [p for p in pieces if p.holds(link)]
            rest = [p for p in pieces if not any(p is m for m in met)]
            whole = Island({}, (0, 0))
            for piece in met:
                whole.cells.update(piece.cells)
                whole.area = _both(whole.area, piece.area)
            for c in link.cells:
                if c < self.joints * self.n:
                    whole.cells.setdefault(c, None)
            pieces = [whole, *rest]
        return pieces

    def _route_net(self, job: NetJob, pressure: float, hard: bool = False) -> None:
        """Join the pieces of a net, nearest first, keeping the links it already has."""
        job.failed = 0
        # Pricing the whole grid takes about as long as this many steps.
        self.budget.spend(len(self.busy) // 100)
        cost, via = self._costs(job, pressure, hard)
        w, n = self.grid.w, self.n
        inf = math.inf
        if via is not None:
            for link in job.links:
                self._reserve_vias(link.cells, via)
        waiting = []
        for piece in self._pieces(job):
            cells = {c: at for c, at in piece.cells.items() if cost[c] < inf}
            if cells or piece.area is not None:
                flat = np.fromiter(cells, np.int64, len(cells)) % n
                waiting.append((cells, flat % w, flat // w, piece.area))
            else:
                job.failed += 1
        if not waiting:
            return

        def weight(piece) -> tuple[bool, int]:
            return piece[3] is not None, len(piece[0])

        tree, tx, ty, area = waiting.pop(max(range(len(waiting)), key=lambda i: weight(waiting[i])))
        inner = len(self.layers) * n
        ax, ay = self._landings(area, cost, via)
        while waiting:
            choice = None
            for k, (_, px, py, _) in enumerate(waiting):
                if not len(px):
                    continue
                cx, cy = int(np.median(px)), int(np.median(py))
                for gx, gy in ((tx, ty), (ax, ay)):
                    if not len(gx):
                        continue
                    dx, dy = np.abs(gx - cx), np.abs(gy - cy)
                    d = np.maximum(dx, dy) + (ROOT2 - 1) * np.minimum(dx, dy)
                    at = int(d.argmin())
                    if choice is None or d[at] < choice[0]:
                        choice = (float(d[at]), k, (int(gx[at]), int(gy[at])))
            if choice is None:
                job.failed += len(waiting)
                return
            _, k, goal = choice
            cells, px, py, other = waiting.pop(k)
            sources = {}
            for cell, anchor in cells.items():
                if anchor is None:
                    sources[cell] = 0.0
                    continue
                y, x = divmod(cell % n, w)
                cx = (anchor[0] - self.grid.x0) / self.grid.step
                cy = (anchor[1] - self.grid.y0) / self.grid.step
                sources[cell] = math.hypot(x - cx, y - cy)
            path = find_path(
                cost, via, n, w, sources, tree, goal, self.tables, self.weight, self.budget,
                None if area is None else area.data, inner,
            )  # fmt: skip
            if path is None:
                job.failed += 1
                if weight((cells, px, py, other)) > weight((tree, tx, ty, area)):
                    tree, tx, ty, area = cells, px, py, other
                    ax, ay = self._landings(area, cost, via)
                continue
            last, plane = path[-1], None
            if last >= inner:
                plane, path[-1] = last, last % n + (n if path[-2] < n else 0)
            end = self.grid.point(last % n) if last not in tree else tree[last]
            job.links.append(Link(path, cells[path[0]], end, plane))
            if via is not None:
                self._reserve_vias(path, via)
            solid = (c for c in path if c < self.joints * n)
            tree = {**dict.fromkeys(solid), **tree, **cells}
            flat = np.fromiter(tree, np.int64, len(tree)) % n
            tx, ty = flat % w, flat // w
            if other is not None:
                area = _both(area, other)
                ax, ay = self._landings(area, cost, via)

    def _landings(self, area: np.ndarray | None, cost, via) -> tuple[np.ndarray, np.ndarray]:
        """Columns and rows where a track may end in a pour, or a via on a plane."""
        if area is None:
            return np.zeros(0, int), np.zeros(0, int)
        open_ = np.asarray(cost) < np.inf
        if via is not None:
            open_ = np.concatenate([open_, np.asarray(via) < np.inf])
        cells = np.flatnonzero(area[: len(open_)] & open_) % self.n
        return cells % self.grid.w, cells // self.grid.w

    def _reserve_vias(self, path: list[int], via: Sequence[float]) -> None:
        for a, b in itertools.pairwise(path):
            if abs(a - b) == self.n:
                for c in (a % self.n + self.via_on_via).tolist():
                    via[c] = math.inf

    def _clashes(self, job: NetJob) -> bool:
        """Note the links that other nets crowd; their crowded cells cost more from now on."""
        if job.used is None or job.track_stamp is None:
            return False
        cells = job.used[self.busy[job.used] > 1]
        vias = job.used_vias[self.via_busy[job.used_vias] > 1]
        self.history[cells] += GRUDGE
        self.via_history[vias] += GRUDGE
        if not len(cells) and not len(vias):
            return False
        bad, bad_vias = set(cells.tolist()), set(vias.tolist())
        job.crowded = [
            link
            for link in job.links
            if not bad.isdisjoint(link.cells)
            or bad_vias
            and any(
                abs(a - b) == self.n and a % self.n in bad_vias
                for a, b in zip(link.cells, link.cells[1:], strict=False)
            )
        ]
        return True

    def run(self, rounds: int, patience: int = 12, repairs: int = REPAIRS) -> list[NetJob]:
        todo = sorted(self.jobs, key=lambda j: (j.span * (1 + 0.2 * self.rng.random()), j.name))
        pressure, growth, limit = PRESSURE
        fewest, kept, stale = len(self.jobs) + 1, {}, 0
        # Settling a crowded board takes work too, so keep a share of it back.
        budget, last = self.budget, self.budget.cap
        budget.cap = budget.used + int(0.75 * max(0, last - budget.used))
        try:
            for _ in range(rounds):
                for job in todo:
                    self._lift(job)
                    job.links = [k for k in job.links if not any(k is c for c in job.crowded)]
                    job.crowded = []
                    self._route_net(job, pressure)
                    self._press(job)
                todo = [job for job in self.jobs if self._clashes(job)]
                if not todo:
                    self.prune()
                    return self.jobs
                stale += 1
                if len(todo) < fewest:
                    fewest, stale = len(todo), 0
                    kept = {job.id: list(job.links) for job in self.jobs}
                if stale > patience:
                    break
                self.rng.shuffle(todo)
                pressure = min(pressure * growth, limit)
        except OutOfWork:
            if not kept:
                kept = {job.id: job.links for job in self.jobs}
        for job in self.jobs:
            self._lift(job)
            job.links = kept[job.id]
            self._press(job)
        budget.cap = last
        self._settle(repairs)
        self.prune()
        return self.jobs

    def _settle(self, repairs: int) -> None:
        """No agreement: lift crowded links until none clash, then lay them where there is room."""
        lifted = []
        while True:
            crowd = [(self._crowding(job), job.span, job.name, job) for job in self.jobs]
            worst = max(crowd)
            if not worst[0]:
                break
            job = worst[-1]
            self._strip(job)
            lifted.append(job)
        try:
            for job in sorted(lifted, key=lambda j: (j.span, j.name)):
                self._reroute(job, 0, hard=True)
            self._repair(repairs)
        except OutOfWork:
            for job in self.jobs:
                job.failed = len(self._pieces(job)) - 1

    def prune(self) -> None:
        """Trim link ends left hanging after the copper they met was moved."""
        for job in self.jobs:
            pads = {cell for island in job.islands for cell in island.cells}
            job.links = [k for k in job.links if len(k.cells) > 1 or k.start or k.end]
            changed = True
            while changed:
                changed = False
                for link in list(job.links):
                    others = pads.union(*(k.cells for k in job.links if k is not link))
                    cells = link.cells
                    first, last = 0, len(cells)
                    while first < last and link.start is None and cells[first] not in others:
                        first += 1
                    while last > first and link.end is None and cells[last - 1] not in others:
                        last -= 1
                    if last - first == len(cells):
                        continue
                    changed = True
                    job.links.remove(link)
                    if last - first > 1:
                        job.links.append(Link(cells[first:last], link.start, link.end, link.plane))

    def _strip(self, job: NetJob) -> None:
        """Remove the links of a net that sit in another net's space."""
        self._clashes(job)
        self._lift(job)
        job.links = [k for k in job.links if not any(k is c for c in job.crowded)]
        job.crowded = []
        self._press(job)

    def _reroute(self, job: NetJob, pressure: float, hard: bool = False) -> None:
        self._lift(job)
        try:
            self._route_net(job, pressure, hard)
        finally:
            self._press(job)

    def _repair(self, repairs: int) -> None:
        """Push a failed net through, relay whatever it displaced, and keep the result if no worse."""
        hopeless: set[int] = set()
        for turn in range(repairs):
            failed = [job for job in self.jobs if job.failed and job.id not in hopeless]
            if not failed:
                return
            job = self.rng.choice(failed)
            before = {j.id: (list(j.links), j.failed) for j in self.jobs}
            total = sum(j.failed for j in self.jobs)
            try:
                self._reroute(job, (30, 5, 100)[turn % 3])
                if job.failed and job.failed >= before[job.id][1]:
                    hopeless.add(job.id)
                moved = [j for j in self.jobs if j is not job and self._crowding(j)]
                for other in moved:
                    self._strip(other)
                self.rng.shuffle(moved)
                for other in moved:
                    self._reroute(other, 0, hard=True)
                worse = sum(j.failed for j in self.jobs) > total or bool(self._crowding(job))
            except OutOfWork:
                self._restore(before)
                raise
            if worse:
                self._restore(before)

    def _restore(self, before: dict[int, tuple[list[Link], int]]) -> None:
        for job in self.jobs:
            links, failed = before[job.id]
            if len(links) != len(job.links) or any(
                a is not b for a, b in zip(links, job.links, strict=True)
            ):
                self._lift(job)
                job.links = links
                self._press(job)
            job.failed = failed

    def _crowding(self, job: NetJob) -> int:
        """How many other nets' keep-outs this net's copper sits in, summed over its cells."""
        over = self.busy[job.used] - 1
        over_vias = self.via_busy[job.used_vias] - 1
        return int(over.sum() + over_vias.sum())
