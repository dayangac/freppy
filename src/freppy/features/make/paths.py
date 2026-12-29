from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

import numpy as np

from ...frep import contours
from .board import Sampled, Work
from .setup import Setup, Tool
from .trace import Middle, close, loops, middles, thin

FINE = 0.005
STEP = 0.025
Kind = Literal["traces", "holes", "outline"]


@dataclass(frozen=True)
class Run:
    """One cut in machine coordinates, (n, 3) with z below zero, begun from above."""

    points: np.ndarray

    @property
    def closed(self) -> bool:
        return len(self.points) > 2 and bool((self.points[0, :2] == self.points[-1, :2]).all())


@dataclass(frozen=True)
class Tight:
    """A stretch between two conductors that the tool cannot pass, in board coordinates."""

    a: str
    b: str
    gap: float
    x: float
    y: float
    points: tuple[tuple[float, float], ...]
    owners: tuple[int, int]


@dataclass(frozen=True)
class Job:
    """The runs of one file, all with one tool."""

    name: str
    kind: Kind
    tool: Tool
    runs: tuple[Run, ...]
    side: str
    mirrored: bool
    tight: tuple[Tight, ...] = ()
    notes: tuple[str, ...] = ()
    gaps: tuple[Middle, ...] = field(default=(), repr=False)


def sample(work: Work, layer: str, reach: float) -> Sampled:
    f = work.frame
    step = max(STEP, math.sqrt((f.width + 2 * reach) * (f.height + 2 * reach) / 36_000_000))
    if step > 0.1:
        raise ValueError("this board is too large to plan tool paths for")
    box = f.x0 - reach, f.y0 - reach, f.x0 + f.width + reach, f.y0 + f.height + reach
    return work.conductors[layer].sample(box, step)


def isolate(work: Work, layer: str, setup: Setup) -> Job:
    tool, turned = setup.trace_tool, work.mirrored(layer)
    width = tool.width(setup.depth)
    radius = width / 2
    names = work.conductors[layer].names
    sampled = sample(work, layer, 0.0)
    step = sampled.step
    lines: list[np.ndarray] = []
    for k in range(setup.passes):
        for loop in loops(sampled, radius + k * width * setup.stepover):
            x, y = loop.T
            area = abs(float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())) / 2
            length = float(np.hypot(*np.diff(loop, axis=0, append=loop[:1]).T).sum())
            # Too narrow for the grid to trace well; the middle line below runs there.
            if area < length * step:
                continue
            lines.append(close(loop, FINE)[:: -1 if turned else 1])
    gaps = middles(sampled, -math.inf, radius + 2 * step)
    fits = radius - max(setup.bite, FINE)
    tight = []
    for gap in gaps:
        good = gap.room >= fits
        for a, b in _stretches(good):
            lines.append(thin(gap.points[a:b], FINE))
        for a, b in _stretches(~good):
            room = gap.room[a:b]
            k = int(np.argmin(room))
            x, y = gap.points[a + k]
            one, two = gap.pair
            tight.append(
                Tight(names[one], names[two], max(2 * float(room[k]), 0.0), float(x), float(y),
                      tuple(map(tuple, thin(gap.points[a:b], 0.02).tolist())), (one, two))
            )  # fmt: skip
    placed = [work.frame.place(p, turned) for p in lines]
    runs = [Run(np.column_stack([p, np.full(len(p), -setup.depth)])) for p in ordered(placed)]
    side = "bottom" if turned else "top"
    return Job(f"traces-{side}", "traces", tool, tuple(runs), layer, turned, tuple(tight), (),
               tuple(gaps))  # fmt: skip


def _stretches(mask: np.ndarray) -> Iterable[tuple[int, int]]:
    edge = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(int), [0]])))
    return zip(edge[::2].tolist(), edge[1::2].tolist(), strict=True)


def steps(total: float, each: float) -> list[float]:
    """Depths of the passes, the last one exactly `total`."""
    count = max(1, math.ceil(total / each - 1e-9))
    return [total * (k + 1) / count for k in range(count)]


def drill(work: Work, setup: Setup) -> Job:
    tool, turned = setup.cut_tool, work.turned
    depths = steps(work.thickness + setup.below, setup.step("holes"))
    r = tool.diameter / 2
    small, stacks = [], []
    for hole in work.board.drills:
        x, y, _, _, a, b, corner = hole.node.box()
        narrow = 2 * (min(a, b) + corner)
        if narrow < tool.diameter - 0.02:
            small.append(narrow)
            continue
        if abs(a - b) < 1e-6:
            path = _circle(np.array([x, y]), max(narrow / 2 - r, 0.0))
        else:
            path = _slot(hole.node, r)
        stacks.append(work.frame.place(path, turned)[:: -1 if turned else 1])
    runs = []
    for path in ordered(stacks):
        level = [np.column_stack([path, np.full(len(path), -d)]) for d in depths]
        runs.append(Run(np.vstack(level)))
    notes = []
    if small:
        notes.append(
            f"{len(small)} {'hole is' if len(small) == 1 else 'holes are'} smaller than the "
            f"{tool.diameter:.2f} mm tool and left out, the smallest {min(small):.2f} mm"
        )
    return Job("holes", "holes", tool, tuple(runs), work.sides[0], turned, (), tuple(notes))


def _circle(centre: np.ndarray, radius: float) -> np.ndarray:
    if radius < FINE:
        return centre[None].copy()
    count = max(12, math.ceil(math.pi / math.acos(max(1 - FINE / 2 / radius, 0.5))))
    turn = -np.linspace(0, 2 * math.pi, count + 1)
    ring = centre + radius * np.column_stack([np.cos(turn), np.sin(turn)])
    ring[-1] = ring[0]
    return ring


def _slot(node, r: float) -> np.ndarray:
    x, y, u, v, a, b, corner = node.box()
    long, short = max(a, b) + corner, min(a, b) + corner
    way = np.array([u, v]) if a >= b else np.array([-v, u])
    side = np.array([-way[1], way[0]])
    reach, off = long - short, max(short - r, 0.0)
    if off < FINE:
        return np.array([x, y]) + np.array([-reach, reach])[:, None] * way
    half = _circle(np.zeros(2), off)
    k = len(half) // 2
    turn = -np.linspace(math.pi / 2, -math.pi / 2, k + 1)
    points = [reach * way + off * (math.cos(t) * way + math.sin(t) * side) for t in turn]
    points += [-p for p in points]
    ring = np.array([x, y]) + np.array([*points, points[0]])
    area = ((ring[:-1, 0] * ring[1:, 1]) - (ring[1:, 0] * ring[:-1, 1])).sum()
    return ring if area < 0 else ring[::-1]


def cut_out(work: Work, setup: Setup) -> Job:
    tool, turned = setup.cut_tool, work.turned
    if work.board.outline is None:
        raise ValueError("this board has no closed outline")
    r = tool.diameter / 2
    total = work.thickness + setup.below
    depths = steps(total, setup.step("outline"))
    top = work.thickness - setup.tab_height
    runs, notes, found = [], [], []
    for loop in contours(work.board.outline, 0.05, r):
        x, y = loop.T
        area = float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum()) / 2
        # On a y-down plane a positive turn is clockwise on the machine.
        outer = _around(work.board.outline, loop)
        if (area > 0) != outer:
            loop = loop[::-1]
        found.append((outer, work.frame.place(close(loop, FINE), turned)[:: -1 if turned else 1]))
    if not setup.tabs:
        notes.append("no tabs are set, so the board comes loose at the end")
    if setup.tabs and top <= 0:
        notes.append(
            "the tabs would be as thick as the board, so there are none and the board comes loose at the end"
        )
    for wanted in (False, True):
        for path in ordered([p for outer, p in found if outer == wanted]):
            spots = tab_spots(path, setup.tabs, setup.tab_width + tool.diameter) if top > 0 else []
            if setup.tabs and top > 0 and len(spots) < setup.tabs:
                what = "the outline" if wanted else "a cutout"
                notes.append(
                    f"room for only {len(spots)} of {setup.tabs} tabs on {what}"
                    if spots
                    else f"no room for tabs on {what}, so that piece comes loose at the end"
                )
            runs.append(Run(np.vstack([_tabbed(path, d, top, spots) for d in depths])))
    inner = sum(not outer for outer, _ in found)
    wanted = len(work.board.outline.loops) - 1
    if inner < wanted:
        notes.append(
            f"{wanted - inner} of the cutouts too narrow for the {tool.diameter:.2f} mm tool"
        )
    return Job("outline", "outline", tool, tuple(runs), work.sides[0], turned, (), tuple(notes))


def _around(outline, loop: np.ndarray) -> bool:
    """Whether the board lies inside of `loop`, not around it."""
    size = [np.ptp(np.array(ring)[:, 0]) * np.ptp(np.array(ring)[:, 1]) for ring in outline.loops]
    x0, y0 = np.array(outline.loops[int(np.argmax(size))]).min(axis=0)
    return bool(loop[:, 0].min() < x0 and loop[:, 1].min() < y0)


def tab_spots(path: np.ndarray, count: int, width: float) -> list[tuple[float, float]]:
    """Stretches of `path` for the tabs, evenly spread and moved off the corners if there is room."""
    if not count:
        return []
    leg = np.hypot(*np.diff(path, axis=0).T)
    along = np.concatenate([[0], np.cumsum(leg)])
    whole = along[-1]
    count = min(count, int(whole / (3 * width)))
    straight = [(a, b) for a, b in pairwise(along) if b - a >= width]
    spots = []
    for k in range(count):
        want = (k + 0.5) * whole / count
        room = 0.5 * whole / count - width
        best = want
        near = [min(max(want, a + width / 2), b - width / 2) for a, b in straight]
        near = [n for n in near if abs(n - want) <= room]
        if near:
            best = min(near, key=lambda n: abs(n - want))
        spots.append((best - width / 2, best + width / 2))
    return spots


def _tabbed(
    path: np.ndarray, depth: float, top: float, spots: list[tuple[float, float]]
) -> np.ndarray:
    if depth <= top or not spots:
        return np.column_stack([path, np.full(len(path), -depth)])
    along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(path, axis=0).T))])

    def at(s: float) -> list[float]:
        return [float(np.interp(s, along, path[:, k])) for k in (0, 1)]

    out = []
    last = 0.0
    for a, b in [*spots, (math.inf, math.inf)]:
        out += [[*p, -depth] for p, s in zip(path, along, strict=True) if last <= s < a]
        if a < math.inf:
            out += [[*at(a), -depth], [*at(a), -top]]
            out += [[*p, -top] for p, s in zip(path, along, strict=True) if a < s < b]
            out += [[*at(b), -top], [*at(b), -depth]]
        last = b
    return np.array(out)


def ordered(paths: list[np.ndarray]) -> list[np.ndarray]:
    """The nearest path next. Loops are entered at their nearest point, open lines at an end."""
    left = list(paths)
    if not left:
        return []
    at = np.zeros(2)
    owner = np.repeat(np.arange(len(left)), [len(p) for p in left])
    spot = np.vstack(left)
    first = np.concatenate([[0], np.cumsum([len(p) for p in left])])
    open_ = [len(p) > 1 and not (p[0] == p[-1]).all() for p in left]
    usable = np.ones(len(spot), bool)
    for i, is_open in enumerate(open_):
        if is_open:
            usable[first[i] + 1 : first[i + 1] - 1] = False
    out = []
    for _ in left:
        d = np.where(usable, np.hypot(*(spot - at).T), np.inf)
        k = int(np.argmin(d))
        i = int(owner[k])
        path, n = left[i], k - first[i]
        if open_[i]:
            path = path if n == 0 else path[::-1]
        elif len(path) > 2 and n:
            path = np.vstack([path[n:-1], path[: n + 1]])
        out.append(path)
        at = path[-1]
        usable[first[i] : first[i + 1]] = False
    return out
