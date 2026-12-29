from __future__ import annotations

import itertools
import math
import time
from typing import Literal

import numpy as np

from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Placement

from .anneal import Annealer
from .board import from_design
from .boxes import Boxes, close_pairs, gap, gap_value
from .check import check_outline, check_spacing
from .cover import Row, cover
from .nodes import Circle, Mirror, Offset, Polygon, Rect, Rotate, Translate, Union, meet
from .nodes import Node as Shape
from .program import (
    Align,
    BoardProgram,
    BoardSize,
    Edge,
    Fixed,
    Group,
    KeepApart,
    Near,
    PlacementError,
    Side,
    SolveResult,
    Violation,
)

STEPS = 500
ROUNDS = 12
PATIENCE = 12
START_SHARE = 0.5
KICKS = 12
KICK_STEPS = 120
REPAIRS = 3
TIME_SHARE = 0.1
MEND_SHARE = 0.05
MENDS = 6
TINY = 1e-6
Method = Literal["shapes", "boxes", "anneal"]


def solve(program: BoardProgram, seed: int | None = None) -> Design:
    """A legal placement, or `PlacementError` explaining what could not be satisfied."""
    result = solve_report(program, seed=seed)
    if not result.ok:
        raise PlacementError(result)
    return result.design


def solve_report(
    program: BoardProgram,
    *,
    seed: int | None = None,
    seconds: float | None = None,
    method: Method = "shapes",
) -> SolveResult:
    """Search for a legal placement and report on the best one found.

    `method` exists for comparison: "boxes" swaps every shape for its bounding box and
    "anneal" also swaps the gradient search for simulated annealing. With `seconds`, counted
    as processor time, the search repeats until something is legal or the time is up, so
    results then depend on the machine; without it a seed always gives the same board.
    """
    clock = time.perf_counter()
    deadline = time.thread_time() + seconds if seconds else math.inf
    task = _Task(program, boxes=method != "shapes")
    note = task.impossible()
    rng = np.random.default_rng(program.seed if seed is None else seed)
    annealer = Annealer(task)
    only_anneal = method == "anneal"
    best = elite = None
    elite_cost = math.inf
    tried = legal = rounds = idle = 0

    def done() -> bool:
        if legal or note:
            return True
        return time.thread_time() >= deadline if seconds else rounds >= ROUNDS

    while rounds == 0 or not done():
        rounds += 1
        fresh = rounds <= 2 or idle >= PATIENCE or only_anneal
        if only_anneal:
            poses = task.snap(annealer.run(rng, deadline))
        elif not fresh:
            poses = task.shake(elite, rng, deadline)
        elif rounds == 1:
            poses = task.snap(task.gradient_search(rng, deadline))
        else:
            # Annealing finds a better arrangement; the gradient then fits the real shapes.
            poses = annealer.run(rng, deadline, START_SHARE)
            order = np.argsort(task.energy(poses, 0.0)[0], kind="stable")[:KICKS]
            fitted = task.descend(poses[order], KICK_STEPS, deadline, polish=True)
            poses = task.snap(np.concatenate([poses[order], fitted]))
        tried += len(poses)
        cost = task.energy(poses, 0.0)[0]
        length = task.wirelength(poses)
        if idle >= PATIENCE:
            elite, elite_cost, idle = None, math.inf, 0
        idle += 1
        mended = 0
        for k in np.lexsort((length, cost)):
            pose = poses[k]
            left = cost[k]
            if left > TINY:
                late = time.thread_time() >= deadline
                if mended >= (REPAIRS if fresh else 1) or legal or (best and (note or late)):
                    break
                mended += 1
                if not note:
                    until = min(deadline, time.thread_time() + (seconds or math.inf) * MEND_SHARE)
                    pose = task.repair(pose, until, gradient=not only_anneal)
                    left = task.energy(pose[None], 0.0)[0][0]
            if left < elite_cost * 0.999:
                elite, elite_cost, idle = pose, left, 0
            elif left > TINY and best:
                continue
            faults = task.faults(pose)
            movable = [f for f in faults if not task.stuck(f)]
            legal += not movable
            score = (
                len(movable) > 0,
                sum(f.amount for f in movable),
                task.wirelength(pose[None])[0],
            )
            if best is None or score < best[0]:
                best = (score, pose, faults)
    score, pose, faults = best
    if faults and not note:
        note = (
            "Fixed parts break the rules by themselves, so no layout can work."
            if any(task.stuck(f) for f in faults)
            else f"No legal layout in {tried} starts. This is a search, not a proof that none exists."
        )
    return SolveResult(
        ok=not faults,
        design=task.design(pose),
        violations=faults,
        wirelength=round(float(score[2]), 3),
        starts=tried,
        legal_starts=legal,
        seconds=round(time.perf_counter() - clock, 3),
        note=note if faults else "",
    )


def _hull(boxes: Boxes) -> Row:
    b = boxes.bounds()
    (x0, y0), (x1, y1) = b[:, :2].min(axis=0), b[:, 2:].max(axis=0)
    return ((x0 + x1) / 2, (y0 + y1) / 2, 1.0, 0.0, (x1 - x0) / 2, (y1 - y0) / 2, 0.0)


def _area(loop: list[tuple[float, float]]) -> float:
    x, y = np.array(loop).T
    return abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))) / 2


def _box(shapes: list[Shape]) -> Rect:
    x, y, _, _, a, b, _ = _hull(Boxes.of(np.concatenate([cover(s) for s in shapes])))
    return Rect(x, y, 2 * a, 2 * b)


def _box_gap(one: Shape, two: Shape) -> float:
    a, b = one.bounds(), two.bounds()
    return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3])


def _within(shape: Shape, yard: Shape) -> bool:
    boxes = Boxes.of(cover(shape))
    x, y = boxes.corners()
    return bool(np.all(yard.distance(x, y) <= -boxes.r[:, None] + TINY))


class _Task:
    """The program as arrays. Poses are (start, part, [x, y, angle]), angle in radians
    turning +x towards +y, which is the opposite of the board's rotation."""

    def __init__(self, program: BoardProgram, boxes: bool = False):
        self.program = program
        self.boxes = boxes
        parts = program.parts
        self.index = {p.ref: i for i, p in enumerate(parts)}
        self.sides = ["top"] * len(parts)
        self.pinned = np.zeros(len(parts), bool)
        self.home = np.zeros((len(parts), 3))
        self.allowed = [
            np.unique(np.mod(np.radians([-r for r in p.rotations]), math.tau)) for p in parts
        ]
        for c in program.constraints:
            if isinstance(c, Side):
                self.sides[self.index[c.part]] = c.side
            if isinstance(c, Fixed):
                i = self.index[c.part]
                self.pinned[i] = True
                self.home[i] = c.x, c.y, -math.radians(c.rotation)
                self.allowed[i] = self.home[i, 2:]
        self.same_turns = all(np.array_equal(a, self.allowed[0]) for a in self.allowed)
        self.fixed_refs = {p.ref for p, pin in zip(parts, self.pinned, strict=True) if pin}

        if isinstance(program.outline, BoardSize):
            w, h = program.outline.width, program.outline.height
            loop = ((0.0, 0.0), (w, 0.0), (w, h), (0.0, h))
        else:
            loop = tuple(program.outline)
        self.outline = Polygon((loop, *(tuple(c) for c in program.cutouts)))
        self.frame = self.outline.bounds()
        self.obstacles = self._obstacles()
        self.plain = isinstance(program.outline, BoardSize) and not program.cutouts
        self.loose = np.array([p.overhang for p in parts])

        self.pads = [[self._pad(i, p) for p in part.pads] for i, part in enumerate(parts)]
        self.taken, self.through, self.copper = [], [], []
        for i in range(len(parts)):
            self._space(i)
        self.body = np.array([_hull(Boxes.of(cover(t))) for t in self.taken])
        self.radius = np.hypot(self.body[:, 4], self.body[:, 5])
        self.body_id, self.body_rows = self._flat(self.taken)
        self.copper_id, self.copper_rows = self._flat(self.copper)
        self._pairs()
        self._links()
        self._rows()
        self._netlist()

    @staticmethod
    def _flat(shapes: list[Shape]) -> tuple[np.ndarray, np.ndarray]:
        rows = [cover(s) for s in shapes]
        owner = np.repeat(np.arange(len(rows)), [len(r) for r in rows])
        return owner, np.concatenate(rows)

    def _flip(self, i: int, shape: Shape) -> Shape:
        return Mirror(shape, "y") if self.sides[i] == "bottom" else shape

    def _pad(self, i: int, pad) -> tuple[tuple[float, float], Shape]:
        """Pad centre and copper in the part frame, flipped top to bottom on the back."""
        short = min(pad.width, pad.height)
        if pad.polygons:
            shape = Union(tuple(Polygon((tuple(p),)) for p in pad.polygons))
        elif pad.shape == "circle":
            shape = Circle(0, 0, short / 2)
        else:
            radius = short / 2 if pad.shape == "oval" else min(pad.corner, short / 2)
            shape = Rect(0, 0, pad.width, pad.height, 0, radius)
        shape = self._flip(i, Translate(Rotate(shape, -pad.rotation), pad.x, pad.y))
        return (pad.x, -pad.y if self.sides[i] == "bottom" else pad.y), shape

    def _space(self, i: int) -> None:
        """What the part occupies on its own side, through the board, and as copper."""
        part = self.program.parts[i]
        shapes = [shape for _, shape in self.pads[i]]
        # Pads may need more room than bodies do; share the difference between both pads.
        extra = max(self.program.clearance - self.program.spacing, 0) / 2
        grown = [Offset(s, extra) if extra else s for s in shapes]
        if part.courtyard:
            yard = self._flip(i, Polygon((tuple(part.courtyard),)))
            poke = [g for g in grown if not _within(g, yard)]
            taken = [yard, *poke]
        else:
            taken = [Rect(0, 0, *part.body), *grown] if part.body else grown
        drilled = [g for g, p in zip(grown, part.pads, strict=True) if p.drill]
        copper = shapes
        if self.boxes or not part.courtyard:
            taken = [_box(taken)]
        if self.boxes:
            drilled, copper = [_box(drilled)] if drilled else [], [_box(copper)]
        self.taken.append(Union(tuple(taken)))
        self.through.append(Union(tuple(drilled)) if drilled else None)
        self.copper.append(Union(tuple(copper)))

    def _obstacles(self) -> np.ndarray:
        """Points on cutouts and inward corners, which body corners alone would miss."""
        points = []
        for n, loop in enumerate(self.outline.loops):
            p = np.array(loop)
            before, after = p - np.roll(p, 1, axis=0), np.roll(p, -1, axis=0) - p
            turn = before[:, 0] * after[:, 1] - before[:, 1] * after[:, 0]
            area = np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
            inward = np.ones(len(p), bool) if n else turn * area < -TINY
            for k in np.nonzero(inward | np.roll(inward, -1))[0]:
                count = max(1, math.ceil(math.hypot(*after[k])))
                points.append(p[k] + np.arange(count)[:, None] / count * after[k])
        return np.concatenate(points)[:2000] if points else np.empty((0, 2))

    def _pairs(self) -> None:
        """Part pairs that must stay apart, each with its box pairs stored in one run."""
        rules = [(i, j, self.program.spacing, -1) for i in range(len(self.pads)) for j in range(i)]
        rules += [
            (self.index[c.a], self.index[c.b], c.distance, k)
            for k, c in enumerate(self.program.constraints)
            if isinstance(c, KeepApart)
        ]
        self.rules = rules
        own = [cover(t) for t in self.taken]
        through = [cover(t) if t else None for t in self.through]
        entries, left, right = [], [], []
        size = 0
        for i, j, need, rule in rules:
            if self.pinned[i] and self.pinned[j]:
                continue
            for one, two in self._meetings(i, j, rule, own, through):
                left.append(np.repeat(one, len(two), axis=0))
                right.append(np.tile(two, (len(one), 1)))
                count = len(one) * len(two)
                entries.append((i, j, need, size, count, rule))
                size += count
        table = np.array(entries, dtype=float).reshape(-1, 6)
        self.pi, self.pj = table[:, 0].astype(int), table[:, 1].astype(int)
        self.need = table[:, 2]
        self.first, self.count = table[:, 3].astype(int), table[:, 4].astype(int)
        self.ruled_pairs = np.nonzero(table[:, 5] >= 0)[0]
        self.box_i = np.concatenate(left) if left else np.empty((0, 7))
        self.box_j = np.concatenate(right) if right else np.empty((0, 7))
        self.pairs_of = [
            np.nonzero((self.pi == i) | (self.pj == i))[0] for i in range(len(self.pads))
        ]

    def _meetings(self, i, j, rule, own, through):
        """Which shapes of two parts can touch: same side, or leads against the far side."""
        if rule >= 0 or self.sides[i] == self.sides[j]:
            yield own[i], own[j]
            return
        if through[i] is not None:
            yield through[i], own[j]
        if through[j] is not None:
            yield own[i], through[j]

    def _links(self) -> None:
        """Maximum distances between two points, from near and group."""
        rows = []
        for k, c in enumerate(self.program.constraints):
            if isinstance(c, Near):
                rows.append((*self._spot(c.a), *self._spot(c.b), c.within, k))
            if isinstance(c, Group):
                ids = [self.index[r] for r in c.parts]
                rows += [
                    (i, (0.0, 0.0), j, (0.0, 0.0), c.within, k)
                    for n, i in enumerate(ids)
                    for j in ids[n + 1 :]
                ]
        self.li = np.array([r[0] for r in rows], dtype=int)
        self.lj = np.array([r[2] for r in rows], dtype=int)
        self.at_i = np.array([r[1] for r in rows]).reshape(-1, 2)
        self.at_j = np.array([r[3] for r in rows]).reshape(-1, 2)
        self.reach = np.array([r[4] for r in rows], dtype=float)
        self.link_rule = [r[5] for r in rows]

    def _spot(self, name: str) -> tuple[int, tuple[float, float]]:
        ref, pin = self.program.locate(name)
        i = self.index[ref]
        if pin is None:
            return i, (0.0, 0.0)
        n = next(n for n, p in enumerate(self.program.parts[i].pads) if p.pin == pin)
        return i, self.pads[i][n][0]

    def _rows(self) -> None:
        """Merge overlapping align constraints, so each set shares one coordinate."""
        self.aligned: list[tuple[int, list[int]]] = []
        for axis, along in ((0, "column"), (1, "row")):
            groups: list[set[int]] = []
            for c in self.program.constraints:
                if isinstance(c, Align) and c.along == along:
                    new = {self.index[r] for r in c.parts}
                    for g in [g for g in groups if g & new]:
                        groups.remove(g)
                        new |= g
                    groups.append(new)
            self.aligned += [(axis, sorted(g)) for g in groups]
        self.ordered = [
            (0 if c.along == "row" else 1, [self.index[r] for r in c.parts], self._equal(c.parts))
            for c in self.program.constraints
            if isinstance(c, Align) and c.ordered
        ]
        self.edges = [
            (self.index[c.part], *{"left": (0, 1, 0), "right": (0, -1, 2),
                                   "top": (1, 1, 1), "bottom": (1, -1, 3)}[c.edge], c.within, k)
            for k, c in enumerate(self.program.constraints)
            if isinstance(c, Edge)
        ]  # fmt: skip

    def _equal(self, refs: list[str]) -> bool:
        """Whether these parts take up the same space, so that they can trade places."""
        keys = {"ref", "value"}
        shapes = [p.model_dump(exclude=keys) for p in self.program.parts if p.ref in refs]
        return all(s == shapes[0] for s in shapes)

    def _netlist(self) -> None:
        self.net_of = {pin: net for net, pins in self.program.nets.items() for pin in pins}
        part, spot, net = [], [], []
        for n, pins in enumerate(self.program.nets.values()):
            for i, at in [self._spot(p) for p in dict.fromkeys(pins)]:
                part.append(i)
                spot.append(at)
                net.append(n)
        self.net_part = np.array(part, dtype=int)
        self.net_spot = np.array(spot).reshape(-1, 2)
        self.net_id = np.array(net, dtype=int)
        self.net_size = np.bincount(self.net_id, minlength=len(self.program.nets)).clip(1)

    def impossible(self) -> str:
        """A cheap proof that nothing can fit, or an empty string."""
        x, y = self.outline.edges[:, 0], self.outline.edges[:, 1]
        u, v = self.outline.edges[:, 2], self.outline.edges[:, 3]
        cuts = np.cumsum([0] + [len(p) for p in self.outline.loops])
        areas = [abs(np.sum((x * v - u * y)[a:b])) / 2 for a, b in itertools.pairwise(cuts)]
        room = areas[0] - sum(areas[1:])
        for side in ("top", "bottom"):
            used = sum(
                _area(p.courtyard) if p.courtyard and not self.boxes else 4 * b[4] * b[5]
                for b, s, p, pin in zip(
                    self.body, self.sides, self.program.parts, self.pinned, strict=True
                )
                # Fixed parts may overlap each other or the edge, so their area proves nothing.
                if s == side and not p.overhang and not pin
            )
            if used > room > 0:
                return (
                    f"Impossible: parts on the {side} need {used:.1f} mm2 but the board has "
                    f"{room:.1f} mm2."
                )
        return ""

    def scatter(self, rng: np.random.Generator, starts: int) -> np.ndarray:
        x0, y0, x1, y1 = self.frame
        n = len(self.pinned)
        x, y = rng.uniform(x0, x1, (starts, n)), rng.uniform(y0, y1, (starts, n))
        turn = np.stack([rng.choice(a, starts) for a in self.allowed], axis=1)
        turn += rng.normal(0, 0.2, turn.shape)
        return self._hold(np.stack([x, y, turn], axis=-1))

    def _hold(self, poses: np.ndarray) -> np.ndarray:
        """Put fixed parts back and give aligned parts their shared coordinate."""
        poses[:, self.pinned] = self.home[self.pinned]
        for axis, ids in self.aligned:
            pinned = [i for i in ids if self.pinned[i]]
            source = poses[:, pinned[:1] or ids, axis]
            free = [i for i in ids if not self.pinned[i]]
            poses[:, free, axis] = source.mean(axis=1, keepdims=True)
        for axis, ids, equal in self.ordered:
            if any(self.pinned[i] for i in ids):
                continue
            line = np.argsort(poses[:, ids, axis], axis=1, kind="stable")[..., None]
            sorted_poses = np.take_along_axis(poses[:, ids], line, axis=1)
            if equal:
                poses[:, ids] = sorted_poses
            else:
                poses[:, ids, axis] = sorted_poses[..., axis]
        return poses

    @staticmethod
    def _place(pose: np.ndarray, rows: np.ndarray) -> Boxes:
        """Boxes in part frames moved to poses; leading shapes broadcast."""
        c, s = np.cos(pose[..., 2]), np.sin(pose[..., 2])
        x, y, u, v, a, b, r = (rows[..., n] for n in range(7))
        if c.shape != x.shape:
            shape = np.broadcast_shapes(c.shape, x.shape)
            a, b, r = (np.broadcast_to(t, shape) for t in (a, b, r))
        return Boxes(
            pose[..., 0] + c * x - s * y, pose[..., 1] + s * x + c * y, c * u - s * v, s * u + c * v,
            a, b, r,
        )  # fmt: skip

    @staticmethod
    def _points(poses, ids, spots):
        p = poses[:, ids]
        c, s = np.cos(p[..., 2]), np.sin(p[..., 2])
        dx, dy = c * spots[:, 0] - s * spots[:, 1], s * spots[:, 0] + c * spots[:, 1]
        return p[..., 0] + dx, p[..., 1] + dy, dx, dy

    def energy(
        self,
        poses,
        pull: float,
        slack: float = 0.0,
        only: int | None = None,
        rules_only: bool = False,
    ):
        """Squared shortfalls plus `pull` times net length, with the gradient over poses."""
        starts, parts = poses.shape[:2]
        cost = np.zeros(starts)
        slopes = np.zeros((3, starts * parts))
        base = np.arange(starts)[:, None] * parts

        def add(at, slope):
            at = at.ravel()
            for k in range(3):
                slopes[k] += np.bincount(at, slope[k].ravel(), slopes.shape[1])

        def push(ids, slope):
            add(base + ids, slope)

        some = slice(None) if only is None else self.pairs_of[only]
        if rules_only:
            some = self.ruled_pairs
        centres = self._centres(poses)
        s, i, j, k, need = self._near(poses, some, slack, centres)
        if len(k):
            one, two = poses[s, i], poses[s, j]
            g = gap(self._place(one, self.box_i[k]), self._place(two, self.box_j[k]))
            short = np.maximum(need - g.value, 0)
            cost += np.bincount(s, short**2, starts)
            fx, fy = 2 * short * g.nx, 2 * short * g.ny
            for ids, pose, sign in ((i, one, 1), (j, two, -1)):
                dx, dy = g.x - pose[:, 0], g.y - pose[:, 1]
                add(s * parts + ids, (sign * fx, sign * fy, sign * (fy * dx - fx * dy)))

        edge = self.program.edge_clearance
        if not rules_only:
            x, y = centres
            edge_room = np.full(x.shape, -math.inf)
            near = slice(None) if only is None else [only]
            edge_room[:, near] = self._edge_field(x[:, near], y[:, near])[0] + self.radius[near]
        limits = (
            (self.copper_id, self.copper_rows, edge, False),
            (self.body_id, self.body_rows, 0.0, True),
        )
        for owner, rows, margin, body in () if rules_only else limits:
            use = ~self.pinned[owner] if only is None else owner == only
            if body:
                use = use & ~self.loose[owner]
            use = np.nonzero(use)[0]
            # Parts deeper inside than their own radius cannot reach the outline.
            s, k = np.nonzero(edge_room[:, owner[use]] > -margin - slack / 2)
            if not len(s):
                continue
            k = use[k]
            who, pose = owner[k], poses[s, owner[k]]
            placed = self._place(pose, rows[k])
            cx, cy = placed.corners()
            grow = (margin + slack / 2 + placed.r)[:, None]
            d, gx, gy = self._edge_field(cx, cy)
            forces = [(np.maximum(d + grow, 0), gx, gy, cx, cy)]
            if len(self.obstacles):
                ox, oy = self.obstacles.T
                d, gx, gy = placed[:, None].gradient(ox, oy)
                forces.append((np.maximum(margin + slack / 2 - d, 0), gx, gy, ox, oy))
            for over, gx, gy, x, y in forces:
                cost += np.bincount(s, np.sum(over**2, axis=1), starts)
                fx, fy = 2 * over * gx, 2 * over * gy
                dx, dy = x - pose[:, 0, None], y - pose[:, 1, None]
                turn = (fy * dx - fx * dy).sum(-1)
                add(s * parts + who, (fx.sum(-1), fy.sum(-1), turn))

        if len(self.li):
            ax, ay, ux, uy = self._points(poses, self.li, self.at_i)
            bx, by, vx, vy = self._points(poses, self.lj, self.at_j)
            d = np.hypot(ax - bx, ay - by)
            over = np.maximum(d - self.reach + slack, 0)
            over = np.where(self.reach < slack, d, over)
            cost += np.sum(over**2, axis=1)
            fx, fy = 2 * over * (ax - bx) / (d + TINY), 2 * over * (ay - by) / (d + TINY)
            push(self.li, (fx, fy, fy * ux - fx * uy))
            push(self.lj, (-fx, -fy, fx * vy - fy * vx))

        for i, axis, sign, side, within, _ in self.edges:
            corners = self._place(poses[:, [i]], self.body[[i]]).corners()
            along = sign * corners[axis][:, 0]
            k = np.argmin(along, axis=1)
            row = np.arange(len(poses))
            over = np.maximum(along[row, k] - sign * self.frame[side] - within + slack / 2, 0)
            cost += over**2
            force = 2 * over * sign
            slopes[axis, base[:, 0] + i] += force
            dx = corners[0][row, 0, k] - poses[:, i, 0]
            dy = corners[1][row, 0, k] - poses[:, i, 1]
            slopes[2, base[:, 0] + i] += force * (-dy if axis == 0 else dx)

        if pull and len(self.net_part):
            x, y, dx, dy = self._points(poses, self.net_part, self.net_spot)
            forces = []
            total = np.zeros(x.shape)
            for t in (x, y):
                off = t - self._net_mean(t)
                total += off**2
                forces.append(off)
            r = np.sqrt(total + 0.01)
            cost += pull * r.sum(axis=1)
            fx, fy = (pull * (f / r - self._net_mean(f / r)) for f in forces)
            push(self.net_part, (fx, fy, fy * dx - fx * dy))
        return cost, slopes.T.reshape(starts, parts, 3)

    def trial_cost(self, pose: np.ndarray, i: int, spots: np.ndarray, pull: float) -> np.ndarray:
        """The energy with part `i` at each spot, less the terms its position cannot change."""
        cost = np.zeros(len(spots))
        some = self.pairs_of[i]
        first = self.pi[some] == i
        other = np.where(first, self.pj[some], self.pi[some])
        x, y = self._centres(pose[None])
        cos, sin = np.cos(spots[:, 2]), np.sin(spots[:, 2])
        bx, by = self.body[i, :2]
        mx, my = spots[:, 0] + cos * bx - sin * by, spots[:, 1] + sin * bx + cos * by
        dx, dy = mx[:, None] - x[0, other], my[:, None] - y[0, other]
        reach = self.radius[i] + self.radius[other] + self.need[some]
        s, pair = np.nonzero(dx * dx + dy * dy < reach * reach)
        s, pair, box = self._spread(some, s, pair)
        if len(box):
            swap = first[pair][:, None]
            mine = np.where(swap, self.box_i[box], self.box_j[box])
            theirs = np.where(swap, self.box_j[box], self.box_i[box])
            value = gap_value(self._place(spots[s], mine), self._place(pose[other[pair]], theirs))
            cost += np.bincount(s, np.maximum(self.need[some][pair] - value, 0) ** 2, len(spots))

        room = self._edge_field(mx, my)[0] + self.radius[i]
        limits = [(self.copper_id, self.copper_rows, self.program.edge_clearance)]
        if not self.loose[i]:
            limits.append((self.body_id, self.body_rows, 0.0))
        for owner, rows, margin in limits:
            near = np.nonzero(room > -margin)[0]
            if not len(near):
                continue
            placed = self._place(spots[near, None], rows[owner == i])
            d = self._edge_field(*placed.corners())[0]
            over = np.maximum(d + (margin + placed.r)[..., None], 0)
            cost[near] += np.sum(over**2, axis=(1, 2))
            if len(self.obstacles):
                d = placed[..., None].distance(*self.obstacles.T)
                cost[near] += np.sum(np.maximum(margin - d, 0) ** 2, axis=(1, 2))

        def ends(part, spot):
            """Points as (spot, point) arrays, moved only where they belong to the part."""
            px, py, *_ = self._points(pose[None], part, spot)
            own = part == i
            u, v = spot[:, 0], spot[:, 1]
            return (
                np.where(own, spots[:, 0, None] + cos[:, None] * u - sin[:, None] * v, px),
                np.where(own, spots[:, 1, None] + sin[:, None] * u + cos[:, None] * v, py),
            )

        links = (self.li == i) | (self.lj == i)
        if links.any():
            ax, ay = ends(self.li[links], self.at_i[links])
            bx, by = ends(self.lj[links], self.at_j[links])
            over = np.maximum(np.hypot(ax - bx, ay - by) - self.reach[links], 0)
            cost += np.sum(over**2, axis=1)
        for who, axis, sign, side, within, _ in self.edges:
            if who == i:
                along = sign * self._place(spots, self.body[i]).corners()[axis]
                cost += np.maximum(along.min(axis=1) - sign * self.frame[side] - within, 0) ** 2
        if len(self.net_part):
            pins = np.isin(self.net_id, self.net_id[self.net_part == i])
            if pull and pins.any():
                size, net = self.net_size, self.net_id[pins]
                total = np.full((len(spots), len(net)), 0.01)
                share = np.zeros((len(net), len(size)))
                share[np.arange(len(net)), net] = 1 / size[net]
                for t in ends(self.net_part[pins], self.net_spot[pins]):
                    total += (t - (t @ share)[:, net]) ** 2
                cost += pull * np.sqrt(total).sum(axis=1)
        return cost

    def rule_energy(self, poses: np.ndarray) -> np.ndarray:
        """The share of the energy that comes from the program's own constraints."""
        return self.energy(poses, 0.0, rules_only=True)[0]

    def _centres(self, poses):
        """Middle of each part's bounding box."""
        c, s = np.cos(poses[..., 2]), np.sin(poses[..., 2])
        x, y = self.body[:, 0], self.body[:, 1]
        return poses[..., 0] + c * x - s * y, poses[..., 1] + s * x + c * y

    def _near(self, poses, some, slack, centres):
        """Box pairs worth measuring: part circles first, then every box pair inside them."""
        pi, pj = self.pi[some], self.pj[some]
        need = self.need[some] + slack
        x, y = centres
        reach = self.radius[pi] + self.radius[pj] + need
        dx, dy = x[:, pi] - x[:, pj], y[:, pi] - y[:, pj]
        start, pair = np.nonzero(dx * dx + dy * dy < reach * reach)
        start, pair, box = self._spread(some, start, pair)
        return start, pi[pair], pj[pair], box, need[pair]

    def _spread(self, some, start, pair):
        """One row for every box pair of the given part pairs."""
        count = self.count[some][pair]
        skip = np.cumsum(count) - count
        ramp = np.arange(int(count.sum())) - np.repeat(skip, count)
        box = np.repeat(self.first[some][pair], count) + ramp
        return np.repeat(start, count), np.repeat(pair, count), box

    def _edge_field(self, x, y):
        """Outline field with its gradient; a plain rectangle needs no edge search."""
        if self.plain:
            x0, y0, x1, y1 = self.frame
            sides = np.stack([x0 - x, x - x1, y0 - y, y - y1])
            k = sides.argmax(axis=0)
            return (
                sides.max(axis=0),
                np.array([-1.0, 1.0, 0.0, 0.0])[k],
                np.array([0.0, 0.0, -1.0, 1.0])[k],
            )
        return self.outline.gradient(x, y)

    def gradient_search(self, rng: np.random.Generator, deadline: float) -> np.ndarray:
        poses = self.scatter(rng, self.program.starts)
        if deadline < math.inf and len(poses) > 2:
            began = time.thread_time()
            self.energy(poses, 1.0, self.program.grid)
            now = time.thread_time()
            # Fewer starts that finish beat many that the clock cuts off.
            fit = (deadline - now) * TIME_SHARE / ((now - began) * STEPS)
            poses = poses[: max(2, int(len(poses) * min(fit, 1)))]
        return self.descend(poses, deadline=deadline)

    def shake(self, pose: np.ndarray, rng: np.random.Generator, deadline: float) -> np.ndarray:
        """Disturb a near miss in several ways and let the gradient settle each one."""
        poses = np.repeat(pose[None], KICKS, axis=0)
        slope = self.energy(pose[None], 0.0)[1][0]
        force = np.hypot(slope[:, 0], slope[:, 1])
        free = np.nonzero(~self.pinned)[0]
        x0, y0, x1, y1 = self.frame
        weight = force[free] + 0.1 * force.max() + TINY
        weight /= weight.sum()
        size = self.radius[free]
        for one in poses:
            for _ in range(int(rng.integers(1, 4))):
                i = int(rng.choice(free, p=weight))
                if rng.random() < 0.5 and len(free) > 1:
                    # Swapping parts of like size disturbs the rest least.
                    like = np.exp(-np.abs(np.log(size / self.radius[i])) * 2) * (free != i)
                    j = int(rng.choice(free, p=like / like.sum()))
                    one[[i, j], :2] = one[[j, i], :2]
                else:
                    one[i, :2] = rng.uniform((x0, y0), (x1, y1))
                    one[i, 2] = rng.choice(self.allowed[i])
        poses[:, free, :2] += rng.normal(0, 0.1, (KICKS, len(free), 2))
        return self.snap(self.descend(self._hold(poses), KICK_STEPS, deadline, polish=True))

    def stuck(self, fault: Violation) -> bool:
        """Whether no movable part could mend this fault."""
        if fault.kind == "clearance" and len(fault.parts) == 1:
            return True
        return bool(fault.parts) and all(r in self.fixed_refs for r in fault.parts)

    def _net_mean(self, values):
        nets = len(self.net_size)
        at = np.arange(len(values))[:, None] * nets + self.net_id
        total = np.bincount(at.ravel(), values.ravel(), len(values) * nets)
        return (total.reshape(-1, nets) / self.net_size)[:, self.net_id]

    def _nearest_turn(self, turn: np.ndarray) -> np.ndarray:
        if self.same_turns:
            allowed = self.allowed[0]
            off = (turn[..., None] - allowed + math.pi) % math.tau - math.pi
            return allowed[np.abs(off).argmin(axis=-1)]
        out = np.empty_like(turn)
        for i, allowed in enumerate(self.allowed):
            off = (turn[:, i, None] - allowed + math.pi) % math.tau - math.pi
            out[:, i] = allowed[np.argmin(np.abs(off), axis=1)]
        return out

    def descend(
        self,
        poses: np.ndarray,
        steps: int = STEPS,
        deadline: float = math.inf,
        polish: bool = False,
    ) -> np.ndarray:
        """Adam: rotations are free at first, then settle on an allowed angle.

        `polish` only untangles what is there: small steps, no net pull, angles kept.
        """
        x0, y0, x1, y1 = self.frame
        size = math.hypot(x1 - x0, y1 - y0) / 60
        speed = np.array([size, size, 0.08])
        m, v = np.zeros_like(poses), np.zeros_like(poses)
        settle = 0 if polish else int(steps * 0.6)
        for n in range(steps):
            if n % 20 == 0 and time.thread_time() > deadline:
                break
            t = n / steps
            pull = 0.0 if polish or t >= 0.85 else 0.6 * (1 - t / 0.85) ** 2
            cost, g = self.energy(poses, pull, self.program.grid)
            if polish and n % 10 == 0 and cost.max() == 0:
                break
            if n < settle:
                target = self._nearest_turn(poses[..., 2])
                g[..., 2] += 4 * (n / settle) ** 2 * np.sin(poses[..., 2] - target)
            else:
                if n == settle:
                    poses[..., 2] = self._nearest_turn(poses[..., 2])
                g[..., 2] = 0
            if polish:
                # Moves in proportion to the overlap, so parts that already fit stay put.
                m = 0.6 * m - 0.2 * g
                poses = self._hold(poses + np.clip(m, -size, size))
                continue
            m = 0.85 * m + 0.15 * g
            v = 0.98 * v + 0.02 * g * g
            step = m / (1 - 0.85 ** (n + 1)) / (np.sqrt(v / (1 - 0.98 ** (n + 1))) + 1e-3)
            rate = 0.5 * (1 + math.cos(math.pi * t)) + 0.01
            poses = self._hold(poses - rate * speed * step)
        poses[..., 2] = self._nearest_turn(poses[..., 2])
        return self._hold(poses)

    def snap(self, poses: np.ndarray) -> np.ndarray:
        grid = self.program.grid
        poses = poses.copy()
        poses[..., :2] = np.round(poses[..., :2] / grid) * grid
        poses[..., 2] = self._nearest_turn(poses[..., 2])
        return self._hold(poses)

    def repair(
        self, pose: np.ndarray, deadline: float = math.inf, gradient: bool = True
    ) -> np.ndarray:
        """Move offending parts to better spots, then let the neighbours make room."""
        best, best_cost = pose, self.energy(pose[None], 0.0)[0][0]
        for _ in range(MENDS):
            if best_cost <= TINY or time.thread_time() > deadline:
                break
            if gradient:
                pose = self.snap(self.descend(pose[None], 150, deadline, polish=True))[0]
            pose = self._relocate(pose, deadline)
            cost = self.energy(pose[None], 0.0)[0][0]
            if cost >= best_cost * 0.99:
                break
            best, best_cost = pose, cost
        return best

    def _relocate(self, pose: np.ndarray, deadline: float) -> np.ndarray:
        """Give one offending part at a time its best spot on a lattice over the board."""
        x0, y0, x1, y1 = self.frame
        grid = self.program.grid
        pose = pose.copy()
        free = np.nonzero(~self.pinned)[0]
        stale: set[int] = set()
        for _ in range(4 * len(free)):
            cost, slope = self.energy(pose[None], 0.0)
            if cost[0] <= TINY or time.thread_time() > deadline:
                break
            force = np.hypot(slope[0, :, 0], slope[0, :, 1])
            force[self.pinned] = 0
            force[list(stale)] = 0
            i = int(np.argmax(force))
            if force[i] <= 0:
                break
            turns = self.allowed[i]
            coarse = max(grid, math.sqrt((x1 - x0) * (y1 - y0) / 1200))
            for pitch, reach in ((coarse, None), (grid, 8)):
                if reach is None:
                    xs, ys = np.arange(x0, x1 + pitch, pitch), np.arange(y0, y1 + pitch, pitch)
                else:
                    near = np.arange(-reach, reach + 1) * pitch
                    xs, ys = pose[i, 0] + near, pose[i, 1] + near
                locked = {axis for axis, ids in self.aligned if i in ids}
                if 0 in locked:
                    xs = pose[[i], 0]
                if 1 in locked:
                    ys = pose[[i], 1]
                spots = np.stack(np.meshgrid(xs, ys, turns, indexing="ij"), -1).reshape(-1, 3)
                loose = [axis for axis in (0, 1) if axis not in locked]
                spots[:, loose] = np.round(spots[:, loose] / grid) * grid
                spots = np.concatenate([pose[None, i], spots])
                cost = self.trial_cost(pose, i, spots, 1e-4)
                best = int(np.argmin(cost))
                if cost[best] < cost[0] - 1e-9:
                    pose[i] = spots[best]
                    stale.clear()
            stale.add(i)
        return self._hold(pose[None])[0]

    def wirelength(self, poses: np.ndarray) -> np.ndarray:
        """Half the perimeter of each net's bounding box, summed."""
        total = np.zeros(len(poses))
        if len(self.net_part):
            x, y, *_ = self._points(poses, self.net_part, self.net_spot)
            for n in range(len(self.net_size)):
                m = self.net_id == n
                if m.any():
                    total += np.ptp(x[:, m], axis=1) + np.ptp(y[:, m], axis=1)
        return total

    def design(self, pose: np.ndarray) -> Design:
        program = self.program
        parts, pads = [], []
        for i, spec in enumerate(program.parts):
            x, y, turn = pose[i]
            degrees = round(-math.degrees(turn), 6) % 360
            back = self.sides[i] == "bottom"
            face, flip = ("B.Cu", -1) if back else ("F.Cu", 1)
            c, s = math.cos(turn), math.sin(turn)
            pins: dict[str, Pin] = {}
            for pad, ((px, py), _) in zip(spec.pads, self.pads[i], strict=True):
                net = self.net_of.get(f"{spec.ref}.{pad.pin}")
                if pad.pin:
                    pins.setdefault(pad.pin, Pin(number=pad.pin, net=net))
                pads.append(
                    Pad(
                        ref=spec.ref,
                        number=pad.pin,
                        net=net,
                        x=round(x + c * px - s * py, 6),
                        y=round(y + s * px + c * py, 6),
                        width=pad.width,
                        height=pad.height,
                        rotation=(degrees + (-pad.rotation if back else pad.rotation)) % 360,
                        shape=pad.shape,
                        corner=pad.corner,
                        layers=["F.Cu", "B.Cu"] if pad.drill else [face],
                        drill=pad.drill,
                        drill_height=pad.drill_height,
                        drill_offset=(pad.drill_offset[0], flip * pad.drill_offset[1]),
                        plated=pad.plated,
                        polygons=[[(px, flip * py) for px, py in loop] for loop in pad.polygons],
                    )
                )
            parts.append(
                Part(
                    ref=spec.ref,
                    value=spec.value,
                    footprint=spec.footprint,
                    pins=list(pins.values()),
                    placement=Placement(
                        x=round(x, 6), y=round(y, 6), rotation=degrees, side=self.sides[i]
                    ),
                )
            )
        nets = [
            Net(name=n, nodes=[Node(ref=r, pin=p) for r, p in map(program.locate, pins)])
            for n, pins in program.nets.items()
        ]
        board = Board(
            outline=[list(loop) for loop in self.outline.loops], layers=["F.Cu", "B.Cu"], pads=pads
        )
        return Design(
            name=program.name, format="kicad", source="frep", parts=parts, nets=nets, board=board
        )

    @staticmethod
    def _world(shape: Shape, pose: np.ndarray) -> Union:
        moved = Translate(Rotate(shape, math.degrees(pose[2])), float(pose[0]), float(pose[1]))
        return Union(moved.leaves)

    def _past_edge(self, shape: Union) -> float:
        """How far a shape reaches past the outline, or a negative number."""
        edges = self.outline.edge_boxes
        worst = -math.inf
        for leaf in shape.leaves:
            row = leaf.box()
            boxes = Boxes.of([row]) if row else leaf.edge_boxes
            x, y = boxes.corners()
            worst = max(worst, float((self.outline.distance(x, y) + boxes.r[:, None]).max()))
            i, j = close_pairs(boxes.bounds(), 0.0, edges.bounds())
            if len(i):
                worst = max(worst, -float(gap(boxes[i], edges[j]).value.min()))
        return worst

    def faults(self, pose: np.ndarray) -> list[Violation]:
        """Everything wrong with a layout, measured exactly and apart from the optimiser."""
        parts, rules = self.program.parts, self.program.constraints
        out: list[Violation] = []

        def report(kind, ids, message, amount, rule=None):
            refs = [parts[i].ref for i in ids]
            out.append(
                Violation(
                    kind=kind,
                    parts=refs,
                    message=message,
                    amount=round(float(amount), 4),
                    constraint=rule,
                )
            )

        one = pose[None]
        placed = [self._world(t, p) for t, p in zip(self.taken, pose, strict=True)]
        leads = [t and self._world(t, p) for t, p in zip(self.through, pose, strict=True)]
        for i, j, need, rule in self.rules:
            pairs = list(self._meetings(i, j, rule, placed, leads))
            near = [meet(a, b).value for a, b in pairs if _box_gap(a, b) < need]
            if not near or (value := min(near)) >= need - TINY:
                continue
            i, j = min(i, j), max(i, j)
            names = f"{parts[i].ref} and {parts[j].ref}"
            have = f"overlap by {-value:.2f} mm" if value < 0 else f"are {value:.2f} mm apart"
            text = f"{names} {have}; at least {need:.2f} mm is required"
            kind = "overlap" if rule < 0 else rules[rule].kind
            report(kind, (i, j), text, need - value, None if rule < 0 else rule)
        for i, part in enumerate(parts):
            depth = 0.0 if part.overhang else self._past_edge(placed[i])
            if depth > TINY:
                report(
                    "outside", (i,), f"{part.ref} reaches {depth:.2f} mm past the outline", depth
                )
        for k, rule in enumerate(self.link_rule):
            ax, ay, *_ = self._points(one, self.li[[k]], self.at_i[[k]])
            bx, by, *_ = self._points(one, self.lj[[k]], self.at_j[[k]])
            d = float(np.hypot(ax - bx, ay - by)[0, 0])
            if d > self.reach[k] + TINY:
                i, j = self.li[k], self.lj[k]
                c = rules[rule]
                a, b = (c.a, c.b) if isinstance(c, Near) else (parts[i].ref, parts[j].ref)
                text = (
                    f"{a} and {b} are {d:.2f} mm apart; at most {self.reach[k]:.2f} mm is allowed"
                )
                report(c.kind, (i, j), text, d - self.reach[k], rule)
        for i, axis, sign, side, within, rule in self.edges:
            corners = self._place(one[:, [i]], self.body[[i]]).corners()
            d = float((sign * corners[axis]).min() - sign * self.frame[side])
            if d > within + TINY:
                text = (
                    f"{parts[i].ref} is {d:.2f} mm from the {rules[rule].edge} edge; at most "
                    f"{within:.2f} mm is allowed"
                )
                report("edge", (i,), text, d - within, rule)
        for k, c in enumerate(rules):
            if isinstance(c, Align):
                ids = [self.index[r] for r in c.parts]
                spread = float(np.ptp(pose[ids, 0 if c.along == "column" else 1]))
                if spread > TINY:
                    report(
                        "align",
                        ids,
                        f"{', '.join(c.parts)} miss one {c.along} by {spread:.2f} mm",
                        spread,
                        k,
                    )
                line = pose[ids, 0 if c.along == "row" else 1]
                back = float(-np.diff(line).min())
                if c.ordered and back > TINY:
                    text = f"{', '.join(c.parts)} are not in this order along their {c.along}"
                    report("align", ids, text, back, k)

        field = from_design(self.design(pose))
        for f in check_spacing(field, self.program.clearance):
            refs = list(dict.fromkeys(loc.ref for loc in f.locations if loc.ref))
            if not any(v.kind == "overlap" and set(v.parts) == set(refs) for v in out):
                out.append(Violation(kind="clearance", parts=refs, message=f.detail, amount=0.01))
        for f in check_outline(field, self.program.edge_clearance):
            refs = [loc.ref for loc in f.locations if loc.ref]
            out.append(
                Violation(kind="outside", parts=refs, message=f"{f.title}. {f.detail}", amount=0.01)
            )
        return sorted(out, key=lambda v: -v.amount)
