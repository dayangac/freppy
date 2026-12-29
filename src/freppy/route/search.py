from __future__ import annotations

import time
from collections.abc import Sequence
from heapq import heapify, heappop, heappush

ROOT2 = 2**0.5
INF = float("inf")
STEPS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
TURN = [0.0, 0.4, 1.5]


class OutOfWork(Exception):
    pass


class Budget:
    """Counts search steps, so a slow machine stops at the same point as a fast one.

    The clock is only a safety stop; `late` says that it fired.
    """

    def __init__(self, steps: int, deadline: float) -> None:
        self.steps = self.cap = steps
        self.used = 0
        self.deadline = deadline
        self.late = False

    def on_time(self) -> bool:
        self.late = self.late or time.monotonic() > self.deadline
        return not self.late

    def spend(self, steps: int) -> None:
        self.used += steps
        if not self.on_time() or self.used > self.cap:
            raise OutOfWork

    @property
    def spent(self) -> bool:
        return self.late or self.used >= self.steps


def moves(width: int, across: float = 1.0, down: float = 1.0):
    """Allowed steps after each heading; the last entry is for a fresh start.

    `across` and `down` scale the cost of horizontal and vertical steps.

    Turns sharper than 90 degrees are left out, so traces never fold back on themselves.
    """
    table = []
    for heading in range(9):
        row = []
        for d, (dx, dy) in enumerate(STEPS):
            turn = 0 if heading == 8 else min((d - heading) % 8, (heading - d) % 8)
            if turn <= 2:
                length = ROOT2 if dx and dy else across if dx else down
                row.append((dy * width + dx, length, d, TURN[turn]))
        table.append(row)
    return table


def find_path(
    cost: Sequence[float],
    via: Sequence[float] | None,
    n: int,
    width: int,
    sources: dict[int, float],
    targets: dict[int, float],
    goal: tuple[int, int],
    tables,
    weight: float,
    budget: Budget,
    area: Sequence[bool] | None = None,
    inner: int = 0,
) -> list[int] | None:
    """A* over cells of one or two layers; `cost` is per step length, infinite when blocked.

    The estimate aims at `goal`, one point of the target copper, but any target cell ends the
    search, so a path that meets the net early may be slightly longer than the best one.
    Cells set in `area` are targets too. From `inner` on it holds planes between the layers, which
    only a via reaches; the path then ends with that number plus the cell.
    """
    gx, gy = goal
    front, back = tables
    k = ROOT2 - 2
    best = dict(sources)
    parent: dict[int, int] = {}
    heap = []
    for i, g in sources.items():
        c = i % n
        dx, dy = abs(c % width - gx), abs(c // width - gy)
        heap.append((g + weight * (dx + dy + k * min(dx, dy)), g, i, 8))
    heapify(heap)
    done = set()
    pops = 0
    get = best.get
    while heap:
        _, g, i, heading = heappop(heap)
        if i in done:
            continue
        done.add(i)
        if i in targets or area is not None and area[i]:
            budget.spend(pops & 2047)
            path = [i]
            while i in parent:
                i = parent[i]
                path.append(i)
            return path[::-1]
        pops += 1
        if not pops & 2047:
            budget.spend(2048)
        for offset, length, d, turn in (front if i < n else back)[heading]:
            j = i + offset
            c = cost[j]
            if c == INF or j in done:
                continue
            new = g + length * c + turn
            if new < get(j, INF):
                best[j] = new
                parent[j] = i
                cell = j % n
                dx, dy = cell % width - gx, cell // width - gy
                if dx < 0:
                    dx = -dx
                if dy < 0:
                    dy = -dy
                # A min() call here costs a measurable share of the whole search.
                low = dx if dx < dy else dy  # noqa: FURB136
                heappush(heap, (new + weight * (dx + dy + k * low), new, j, d))
        if via is not None:
            cell = i % n
            c = via[cell]
            if c != INF:
                if area is not None and area[inner + cell] and g + c < get(inner + cell, INF):
                    best[inner + cell] = g + c
                    parent[inner + cell] = i
                    heappush(heap, (g + c, g + c, inner + cell, 8))
                j = cell if i >= n else cell + n
                new = g + c
                if j not in done and cost[j] != INF and new < get(j, INF):
                    best[j] = new
                    parent[j] = i
                    dx, dy = abs(cell % width - gx), abs(cell // width - gy)
                    heappush(heap, (new + weight * (dx + dy + k * min(dx, dy)), new, j, 8))
    budget.spend(pops & 2047)
    return None
