from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

import numpy as np

from .boxes import Boxes
from .cover import cover

if TYPE_CHECKING:
    from .solve import _Task

CHAINS = 48
SWEEPS = 400
HOT, COLD = 2.0, 0.01
PULL = 0.003
# Share of the clock for one run; the rest is for repair and checking.
SHARE = 0.8
# A linear shortfall keeps pushing when the overlap is already tiny.
POWER = 1.0


class Annealer:
    """Simulated annealing over bounding boxes.

    It is one of the two baselines, and also gives the gradient solver its later starts.

    Many chains run side by side. Each step moves the same part in every chain and keeps or
    drops the move chain by chain, so numpy does the work instead of a Python loop.
    """

    def __init__(self, task: _Task):
        self.task = task
        n = len(task.pinned)
        self.free = np.nonzero(~task.pinned)[0]
        self.turns = max(len(a) for a in task.allowed)
        shape = (n, self.turns)
        self.angle = np.zeros(shape)
        for i, a in enumerate(task.allowed):
            self.angle[i] = a[np.arange(self.turns) % len(a)]
        self.choices = np.array([len(a) for a in task.allowed])
        self.wide = np.full((2, *shape, 4), 0.0)
        self.has = np.zeros((2, n), bool)
        for i in range(n):
            own = 0 if task.sides[i] == "top" else 1
            for side, part in ((own, task.taken[i]), (1 - own, task.through[i])):
                if part is None:
                    continue
                self.has[side, i] = True
                for k in range(self.turns):
                    self.wide[side, i, k] = self._extent(part, self.angle[i, k])
        self.copper = np.array(
            [[self._extent(task.copper[i], self.angle[i, k]) for k in range(self.turns)]
             for i in range(n)]
        )  # fmt: skip
        self.pins = [np.nonzero(task.net_part == i)[0] for i in range(n)]
        self.ruled = bool(len(task.li) or task.edges or any(r >= 0 for *_, r in task.rules))

    @staticmethod
    def _extent(shape, angle: float) -> np.ndarray:
        """Centre offset and half size of the turned box."""
        rows = cover(shape)
        placed = _turned(rows, angle)
        b = Boxes.of(placed).bounds()
        (x0, y0), (x1, y1) = b[:, :2].min(axis=0), b[:, 2:].max(axis=0)
        return np.array([(x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2])

    def _cost(self, i: int, x, y, k, skip: int = -1) -> np.ndarray:
        """Shortfall of part `i` at a trial position in each chain, squared."""
        task = self.task
        total = np.zeros(len(x))
        for side in (0, 1):
            if not self.has[side, i]:
                continue
            others = self.has[side].copy()
            others[i] = False
            if skip >= 0:
                others[skip] = False
            if not others.any():
                continue
            box = self.wide[side, i, k]
            b = self.box[side][:, others]
            dx = np.abs(b[..., 0] - (x + box[:, 0])[:, None]) - b[..., 2] - box[:, 2, None]
            dy = np.abs(b[..., 1] - (y + box[:, 1])[:, None]) - b[..., 3] - box[:, 3, None]
            # Boxes meet at a corner when both gaps are positive, so distance is Euclidean there.
            apart = np.where((dx > 0) & (dy > 0), np.hypot(dx, dy), np.maximum(dx, dy))
            total += np.sum(np.maximum(task.program.spacing - apart, 0) ** POWER, axis=1)
        edge = [(self.copper[i, k], task.program.edge_clearance)]
        if not task.loose[i]:
            own = 0 if task.sides[i] == "top" else 1
            edge.append((self.wide[own, i, k], 0.0))
        for box, margin in edge:
            total += self._edge(x + box[:, 0], y + box[:, 1], box[:, 2], box[:, 3], margin)
        return total

    def _edge(self, x, y, a, b, margin) -> np.ndarray:
        task = self.task
        if task.plain:
            x0, y0, x1, y1 = task.frame
            over = np.stack([x0 - x + a, x + a - x1, y0 - y + b, y + b - y1]) + margin
            return 2 * np.sum(np.maximum(over, 0) ** POWER, axis=0)
        cx = x[:, None] + a[:, None] * np.array([-1, 1, 1, -1])
        cy = y[:, None] + b[:, None] * np.array([-1, -1, 1, 1])
        over = np.maximum(task.outline.distance(cx, cy) + margin, 0)
        total = np.sum(over**POWER, axis=1)
        if len(task.obstacles):
            ox, oy = task.obstacles.T
            depth = np.minimum(a[:, None] - np.abs(ox - x[:, None]),
                               b[:, None] - np.abs(oy - y[:, None]))  # fmt: skip
            total += np.sum(np.maximum(depth + margin, 0) ** POWER, axis=1)
        return total

    def _pull(self, i: int, x, y, k) -> np.ndarray:
        """Distance from this part's pins to the middle of their nets."""
        pins = self.pins[i]
        if not len(pins):
            return np.zeros(len(x))
        px, py = self._pin_spots(i, x, y, k)
        mid = self.middle[:, self.task.net_id[pins]]
        return np.sum(np.hypot(px - mid[..., 0], py - mid[..., 1]), axis=1)

    def _pin_spots(self, i, x, y, k):
        spot = self.task.net_spot[self.pins[i]]
        c, s = np.cos(self.angle[i, k])[:, None], np.sin(self.angle[i, k])[:, None]
        return x[:, None] + c * spot[:, 0] - s * spot[:, 1], y[:, None] + s * spot[:, 0] + c * spot[
            :, 1
        ]

    def _rules(self, i: int, x, y, k) -> np.ndarray:
        if not self.ruled:
            return np.zeros(len(x))
        poses = self.poses()
        poses[:, i] = np.stack([x, y, self.angle[i, k]], axis=1)
        return self.task.rule_energy(poses)

    def poses(self) -> np.ndarray:
        return np.stack(
            [self.x, self.y, np.take_along_axis(self.angle[None], self.k[..., None], 2)[..., 0]], -1
        )

    def _write(self, i: int, keep, x, y, k) -> None:
        if not keep.any():
            return
        x, y, k = x[keep], y[keep], k[keep]
        pins = self.pins[i]
        if len(pins):
            old = self._pin_spots(i, self.x[:, i], self.y[:, i], self.k[:, i])
            share = 1 / self.task.net_size[self.task.net_id[pins]]
        self.x[keep, i], self.y[keep, i], self.k[keep, i] = x, y, k
        if len(pins):
            new = self._pin_spots(i, self.x[:, i], self.y[:, i], self.k[:, i])
            for axis in (0, 1):
                move = (new[axis] - old[axis]) * share
                np.add.at(self.middle[..., axis], (slice(None), self.task.net_id[pins]), move)
        for side in (0, 1):
            if self.has[side, i]:
                box = self.wide[side, i, k]
                self.box[side][keep, i] = np.stack(
                    [x + box[:, 0], y + box[:, 1], box[:, 2], box[:, 3]], axis=1
                )

    def _start(self, rng) -> None:
        task = self.task
        poses = task.scatter(rng, CHAINS)
        n = len(task.pinned)
        self.x, self.y = poses[..., 0].copy(), poses[..., 1].copy()
        self.k = rng.integers(0, self.choices, (CHAINS, n))
        self.box = []
        for side in (0, 1):
            wide = self.wide[side][np.arange(n), self.k]
            self.box.append(np.stack([self.x + wide[..., 0], self.y + wide[..., 1],
                                      wide[..., 2], wide[..., 3]], axis=-1))  # fmt: skip
        self.middle = np.zeros((CHAINS, len(task.net_size), 2))
        if len(task.net_part):
            px, py, *_ = task._points(self.poses(), task.net_part, task.net_spot)
            for axis, t in enumerate((px, py)):
                np.add.at(self.middle[..., axis], (slice(None), task.net_id), t)
            self.middle /= task.net_size[:, None]

    def run(self, rng: np.random.Generator, deadline: float, share: float = SHARE) -> np.ndarray:
        self._start(rng)
        task = self.task
        if not len(self.free):
            return self.poses()
        x0, y0, x1, y1 = task.frame
        size = max(x1 - x0, y1 - y0)
        steps = SWEEPS * len(self.free)
        grid = task.program.grid
        reach = np.full(CHAINS, size / 3)
        taken = np.zeros(CHAINS)
        began = time.perf_counter()
        # Cooling follows whichever runs out first, steps or time, so a run always gets cold.
        allowed = (deadline - began) * share
        for n in range(steps):
            if n % 64 == 0:
                spent = (time.perf_counter() - began) / allowed if allowed > 0 else 1.0
                if spent >= 1:
                    break
                done = max(n / steps, spent)
                heat = HOT * (COLD / HOT) ** done
                pull = PULL * (1 - done)
                if n:
                    rate = taken / 64
                    reach = np.clip(reach * np.exp(rate - 0.4), 2 * grid, size / 2)
                    taken[:] = 0
            i = int(rng.choice(self.free))
            kind = rng.random()
            if kind < 0.12 and len(self.free) > 1:
                taken += self._swap(rng, i, heat, pull)
                continue
            x, y, k = self.x[:, i], self.y[:, i], self.k[:, i]
            nx, ny, nk = x, y, k
            if kind < 0.3 and self.choices[i] > 1:
                nk = (k + rng.integers(1, self.choices[i], CHAINS)) % self.choices[i]
                nx = x + rng.normal(0, 0.3, CHAINS) * reach
                ny = y + rng.normal(0, 0.3, CHAINS) * reach
            elif kind < 0.35:
                nx, ny = rng.uniform(x0, x1, CHAINS), rng.uniform(y0, y1, CHAINS)
            else:
                nx = x + rng.normal(0, 1, CHAINS) * reach
                ny = y + rng.normal(0, 1, CHAINS) * reach
            nx = np.round(np.clip(nx, x0, x1) / grid) * grid
            ny = np.round(np.clip(ny, y0, y1) / grid) * grid
            change = self._score(i, nx, ny, nk, pull) - self._score(i, x, y, k, pull)
            keep = (change <= 0) | (rng.random(CHAINS) < np.exp(-np.maximum(change, 0) / heat))
            taken += keep
            self._write(i, keep, nx, ny, nk)
        return self.poses()

    def _score(self, i, x, y, k, pull, skip=-1):
        return (
            self._cost(i, x, y, k, skip) + pull * self._pull(i, x, y, k) + self._rules(i, x, y, k)
        )

    def _swap(self, rng, i: int, heat: float, pull: float) -> np.ndarray:
        """Exchange two parts' places."""
        j = int(rng.choice(self.free))
        if j == i:
            return np.zeros(CHAINS)
        spots = [(self.x[:, p].copy(), self.y[:, p].copy(), self.k[:, p].copy()) for p in (i, j)]
        (xi, yi, ki), (xj, yj, kj) = spots
        before = self._score(i, xi, yi, ki, pull) + self._score(j, xj, yj, kj, pull, i)
        everyone = np.ones(CHAINS, bool)
        self._write(i, everyone, xj, yj, ki)
        self._write(j, everyone, xi, yi, kj)
        after = self._score(i, xj, yj, ki, pull) + self._score(j, xi, yi, kj, pull, i)
        change = after - before
        undo = (change > 0) & (rng.random(CHAINS) >= np.exp(-np.maximum(change, 0) / heat))
        self._write(i, undo, xi, yi, ki)
        self._write(j, undo, xj, yj, kj)
        return ~undo


def _turned(rows: np.ndarray, angle: float) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    x, y, u, v = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
    return np.column_stack(
        [c * x - s * y, s * x + c * y, c * u - s * v, s * u + c * v, rows[:, 4:]]
    )
