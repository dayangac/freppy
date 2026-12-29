from __future__ import annotations

import heapq
import math
from collections import defaultdict
from collections.abc import Iterable

import numpy as np

from .shapes import Box, Dir, Group, Spot, Wire

HALF = 170
SIZE = 4 * HALF + 1
DIRS: tuple[Dir, ...] = ((1, 0), (0, 1), (-1, 0), (0, -1))
Point = tuple[int, int]


def _span(a: float, b: float, grow: float) -> tuple[int, int]:
    lo = math.ceil((a - grow) * 2 - 1e-6) + 2 * HALF
    hi = math.floor((b + grow) * 2 + 1e-6) + 2 * HALF
    return max(lo, 0), min(hi, SIZE - 1)


class Canvas:
    """What is drawn in one block, on a raster of half a grid step."""

    def __init__(self) -> None:
        self.solid = np.zeros((SIZE, SIZE), dtype=bool)
        self.lines = np.zeros((SIZE, SIZE), dtype=bool)
        # Wire pieces of one grid step, named by their left or upper end.
        self.across: dict[Point, str] = {}
        self.along: dict[Point, str] = {}
        self.corner: dict[Point, str] = {}
        self.pins: dict[Point, tuple[str, Dir]] = {}
        # The two steps in front of a pin that has no wire yet, with its net and place.
        self.waiting: dict[Point, tuple[str, Point]] = {}
        self.boxes: list[Box] = []
        self._sums: tuple[np.ndarray, np.ndarray] | None = None

    # Drawing

    def block(self, box: Box, grow: float = 0.1) -> None:
        x0, x1 = _span(box[0], box[2], grow)
        y0, y1 = _span(box[1], box[3], grow)
        self.solid[y0 : y1 + 1, x0 : x1 + 1] = True
        self.boxes.append(box)
        self._sums = None

    def pin(self, spot: Spot | Point, net: str, out: Dir = (0, 0)) -> None:
        at = (spot.x, spot.y) if isinstance(spot, Spot) else spot
        out = spot.out if isinstance(spot, Spot) else out
        self.pins[at] = (net, out)
        self.corner[at] = net
        if out != (0, 0):
            for step in (1, 2):
                self.waiting[at[0] + out[0] * step, at[1] + out[1] * step] = (net, at)
        self.lines[2 * at[1] + 2 * HALF, 2 * at[0] + 2 * HALF] = True
        self._sums = None

    def wire(self, w: Wire) -> None:
        if (w.x1, w.y1) == (w.x2, w.y2):
            return
        x0, y0, x1, y1 = map(int, w.box)
        if y0 == y1:
            for x in range(x0, x1):
                self.across[x, y0] = w.net
        else:
            for y in range(y0, y1):
                self.along[x0, y] = w.net
        self.corner[x0, y0] = self.corner[x1, y1] = w.net
        self.lines[2 * y0 + 2 * HALF : 2 * y1 + 2 * HALF + 1,
                   2 * x0 + 2 * HALF : 2 * x1 + 2 * HALF + 1] = True  # fmt: skip
        self._sums = None

    def add(self, group: Group) -> None:
        for symbol in group.symbols:
            for box in symbol.solids():
                self.block(box, 0.55)
            for box in (*symbol.stems(), *symbol.numbers()):
                self.block(box, 0.2)
            for text in symbol.texts:
                self.block(text.box, 0.35)
        for label in group.labels:
            self.block(label.box)
            self.corner[label.x, label.y] = label.net
        for w in group.wires:
            self.wire(w)

    # Looking

    def nets_at(self, p: Point) -> set[str]:
        x, y = p
        found = {self.across.get(p), self.across.get((x - 1, y)), self.along.get(p),
                 self.along.get((x, y - 1)), self.corner.get(p)}  # fmt: skip
        return {n for n in found if n is not None}

    def arms(self, p: Point) -> dict[Dir, str]:
        x, y = p
        found = {(1, 0): self.across.get(p), (-1, 0): self.across.get((x - 1, y)),
                 (0, 1): self.along.get(p), (0, -1): self.along.get((x, y - 1))}  # fmt: skip
        return {d: n for d, n in found.items() if n is not None}

    def points(self, net: str) -> list[Point]:
        """Every grid point of this net."""
        found = {p for p, (n, _) in self.pins.items() if n == net}
        for (x, y), n in self.across.items():
            if n == net:
                found |= {(x, y), (x + 1, y)}
        for (x, y), n in self.along.items():
            if n == net:
                found |= {(x, y), (x, y + 1)}
        return sorted(found)

    def is_solid(self, x: float, y: float) -> bool:
        i, j = round(2 * y) + 2 * HALF, round(2 * x) + 2 * HALF
        return not (0 <= i < SIZE and 0 <= j < SIZE) or bool(self.solid[i, j])

    def _integrals(self) -> tuple[np.ndarray, np.ndarray]:
        if self._sums is None:
            self._sums = tuple(
                np.pad(np.cumsum(np.cumsum(a, axis=0, dtype=np.int32), axis=1), ((1, 0), (1, 0)))
                for a in (self.solid | self.lines, self.solid)
            )
        return self._sums

    def clear(self, group: Group, xs: np.ndarray, ys: np.ndarray, room: float = 0.6) -> np.ndarray:
        """For each shift (ys by xs), whether the group touches nothing that is there."""
        everything, _ = self._integrals()
        good = np.ones((len(ys), len(xs)), dtype=bool)
        todo = [(b, room) for b in group.solids()]
        todo += [(w.box, 0.6) for w in group.wires]
        todo += [((p.x, p.y, p.x, p.y), 0.6) for p in group.ports]
        for box, grow in todo:
            x0, x1 = _span(box[0], box[2], grow)
            y0, y1 = _span(box[1], box[3], grow)
            left, right = x0 + 2 * xs, x1 + 2 * xs + 1
            top, bottom = y0 + 2 * ys, y1 + 2 * ys + 1
            ok = (left >= 0) & (right <= SIZE)
            ok = ok[None, :] & ((top >= 0) & (bottom <= SIZE))[:, None]
            left, right = np.clip(left, 0, SIZE), np.clip(right, 0, SIZE)
            top, bottom = np.clip(top, 0, SIZE)[:, None], np.clip(bottom, 0, SIZE)[:, None]
            count = (everything[bottom, right] - everything[top, right]
                     - everything[bottom, left] + everything[top, left])  # fmt: skip
            good &= ok & (count == 0)
        return good

    # Wires

    def route(
        self,
        net: str,
        start: Point,
        outs: Iterable[Dir],
        limit: float,
        goals: set[Point] | None = None,
    ) -> tuple[float, list[Point]] | None:
        """The cheapest wire from `start` to anything of the same net, or None above `limit`."""
        goals = set(self.points(net)) - {start} if goals is None else goals - {start}
        if not goals:
            return None
        gx0, gx1 = min(p[0] for p in goals), max(p[0] for p in goals)
        gy0, gy1 = min(p[1] for p in goals), max(p[1] for p in goals)

        def rest(p: Point) -> float:
            return max(gx0 - p[0], 0, p[0] - gx1) + max(gy0 - p[1], 0, p[1] - gy1)

        heap: list = []
        count = 0
        best: dict[tuple[Point, Dir], float] = {}
        before: dict[tuple[Point, Dir], tuple[Point, Dir] | None] = {}
        for d in outs:
            state = (start, d)
            best[state] = 0.0
            before[state] = None
            heapq.heappush(heap, (rest(start), count, state))
            count += 1
        while heap:
            estimate, _, state = heapq.heappop(heap)
            p, d = state
            cost = best[state]
            if estimate > cost + rest(p) + 1e-9:
                continue
            if estimate > limit:
                return None
            if p in goals and p != start:
                path = [p]
                while (state := before[state]) is not None:
                    path.append(state[0])
                return cost, path[::-1]
            through = p != start and bool(self._others(p, net))
            for turn in DIRS:
                if turn == (-d[0], -d[1]) or (p == start and turn != d) or (through and turn != d):
                    continue
                q = (p[0] + turn[0], p[1] + turn[1])
                step = self._step(p, q, turn, net, goals)
                if step is None:
                    continue
                total = cost + step + (3.0 if turn != d else 0.0)
                if q in goals:
                    total += self._landing(q, turn, net)
                key = (q, turn)
                if total < best.get(key, math.inf) - 1e-9:
                    best[key] = total
                    before[key] = state
                    count += 1
                    heapq.heappush(heap, (total + rest(q), count, key))
        return None

    def _others(self, p: Point, net: str) -> set[str]:
        return self.nets_at(p) - {net}

    def _step(self, p: Point, q: Point, d: Dir, net: str, goals: set[Point]) -> float | None:
        low = (min(p[0], q[0]), min(p[1], q[1]))
        if low in (self.across if d[0] else self.along):
            return None
        if self.is_solid((p[0] + q[0]) / 2, (p[1] + q[1]) / 2):
            return None
        if q in goals:
            return 1.0
        if self.is_solid(*q) or self.corner.get(q, net) != net:
            return None
        cost = 1.0
        others = self._others(q, net)
        if others:
            arms = self.arms(q)
            if any((a[0] != 0) == (d[0] != 0) for a, n in arms.items() if n != net):
                return None
            cost += 7.0
        if self.waiting.get(q, (net,))[0] != net:
            cost += 6.0
        # A wire that hugs a symbol or a text reads badly.
        side = (0.5, 0) if d[1] else (0, 0.5)
        if self.is_solid(q[0] + side[0], q[1] + side[1]) or self.is_solid(
            q[0] - side[0], q[1] - side[1]
        ):
            cost += 1.5
        return cost

    def _landing(self, q: Point, d: Dir, net: str) -> float:
        arms = self.arms(q)
        if q in self.pins:
            out = self.pins[q][1]
            if out != (0, 0) and not arms and out != (-d[0], -d[1]):
                return 4.0
        return 5.0 if len(arms) >= 3 else 0.0 if not arms else 0.5

    def served(self, pins: set[Point]) -> None:
        self.waiting = {p: w for p, w in self.waiting.items() if w[1] not in pins}

    def draw(self, net: str, path: list[Point]) -> None:
        """Add a route as straight wires."""
        start = path[0]
        for i in range(1, len(path)):
            last = i == len(path) - 1
            if not last:
                a, b, c = path[i - 1], path[i], path[i + 1]
                if (b[0] - a[0], b[1] - a[1]) == (c[0] - b[0], c[1] - b[1]):
                    continue
            self.wire(Wire(net, *start, *path[i]))
            start = path[i]
        self.served(set(path))

    # Results

    def pieces(self, net: str) -> list[set[Point]]:
        """Connected parts of the net: wires and pins that touch."""
        todo = set(self.points(net))
        found = []
        while todo:
            seed = min(todo)
            seen, stack = {seed}, [seed]
            while stack:
                p = stack.pop()
                for d, n in self.arms(p).items():
                    q = (p[0] + d[0], p[1] + d[1])
                    if n == net and q not in seen:
                        seen.add(q)
                        stack.append(q)
            todo -= seen
            found.append(seen)
        return found

    def finished(self, stops: set[Point]) -> tuple[list[Wire], list[tuple[Point, str]]]:
        """Straight wires split where they join, and the places that need a dot."""
        nodes: dict[Point, str] = {}
        dots = []
        ends: set[Point] = set()
        for (x, y), n in self.across.items():
            nodes[x, y] = nodes[x + 1, y] = n
        for (x, y), n in self.along.items():
            nodes.setdefault((x, y), n)
            nodes.setdefault((x, y + 1), n)
        for p in nodes:
            arms = self.arms(p)
            by_net: dict[str, list[Dir]] = defaultdict(list)
            for d, n in arms.items():
                by_net[n].append(d)
            for net, dirs in by_net.items():
                total = len(dirs) + sum(1 for q, (n, _) in self.pins.items() if q == p and n == net)
                straight = len(dirs) == 2 and dirs[0] == (-dirs[1][0], -dirs[1][1])
                if total >= 3:
                    dots.append((p, net))
                if not straight or total >= 3 or p in stops:
                    ends.add(p)
        wires = []
        for table, d in ((self.across, (1, 0)), (self.along, (0, 1))):
            for p, n in sorted(table.items()):
                back = (p[0] - d[0], p[1] - d[1])
                if table.get(back) == n and p not in ends:
                    continue
                q = p
                while table.get(q) == n:
                    q = (q[0] + d[0], q[1] + d[1])
                    if q in ends:
                        break
                wires.append(Wire(n, *p, *q))
        return wires, sorted(set(dots))
