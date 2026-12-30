from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel

from .raster import closest, components
from .setup import Setup, Tool
from .simulate import Copper, Left, Moves, depths, removed

FINE = 0.009
HAIR = 1e-6


class Slip(BaseModel):
    """How far the copper may lie off in one direction, in mm, and what goes wrong first there.

    `through` is the height at which the first track, of `cut`, is cut through."""

    by: float
    what: Literal["through", "joined", "thin", "split", "lost", "deep", "lift"]
    nets: list[str] = []
    x: float | None = None
    y: float | None = None
    through: float | None = None
    cut: str = ""


class Level(BaseModel):
    """How far the copper may lie from the height where Z was set to zero."""

    lower: Slip
    higher: Slip
    text: list[str] = []
    warning: str = ""


@dataclass(frozen=True)
class Strip:
    """A track in machine coordinates. `thin` ones are under the limit on a flat board too."""

    net: str
    ends: np.ndarray
    width: float
    thin: bool


class Cuts:
    """What the tool leaves at a height, simulated once for each width of the cut."""

    def __init__(self, moves: Moves, tool: Tool, copper: Copper, step: float):
        self.moves, self.tool, self.copper, self.step = moves, tool, copper, step
        self.deep = depths(moves)
        self.levels = np.unique(self.deep[self.deep > 0])
        self.deepest = float(self.levels.max(initial=0))
        low = self.deep > 0
        self.starts, self.stops = moves.points[:-1, :2][low], moves.points[1:, :2][low]
        self.rise = 0.0
        self._ways: list[np.ndarray] = []
        self._left: dict[tuple, Left] = {}
        self._masks: dict[tuple, np.ndarray] = {}

    def _widths(self, level: float) -> tuple[float, ...]:
        return tuple(self.tool.width(d - level) if d - level > 1e-9 else 0.0 for d in self.levels)

    def mask(self, level: float) -> np.ndarray:
        key = self._widths(level)
        if key not in self._masks:
            # Only the last few are used again, and each is as large as the board.
            self._masks = dict(list(self._masks.items())[-1:]) | {key: self._cut(level, key)}
        return self._masks[key]

    def _cut(self, level: float, widths: tuple[float, ...]) -> np.ndarray:
        half, shape = (self.step / 2, self.step / 2), self.copper.mask.shape
        if self.tool.kind == "flat":
            return removed(self.moves, self.tool, self.step, half, shape, level)
        if not self._ways:
            for d in self.levels:
                widest = self.tool.width(d + self.rise) / 2 + self.step
                radii = np.where(self.deep == d, widest, 0.0)
                self._ways.append(closest(shape, self.moves.points[:, :2], radii, self.step, half))
        gone = np.zeros(shape, bool)
        for way, width in zip(self._ways, widths, strict=True):
            if width:
                gone |= way <= (width / 2 / self.step) ** 2
        return gone

    def left(self, level: float) -> Left:
        key = self._widths(level)
        if key not in self._left:
            self._left[key] = self.copper.after(self.mask(level))
        return self._left[key]

    def under(self, level: float) -> Left:
        """What stays joined at `level`. Cuts only get narrower on the way down, so a clean lowest
        one speaks for all above it."""
        if level < self.deepest - HAIR and not (low := self.left(self.deepest - HAIR)).joined:
            return low
        return self.left(level)

    def beside(self, strip: Strip, radius: float) -> tuple[tuple[float, float], np.ndarray]:
        """From the middle of a track to the nearest way of the tool on its left and right, and
        the place of the nearer one. Ways out of reach of `radius` count as infinitely far."""
        a, b = strip.ends
        reach = strip.width / 2 + radius
        low, high = np.minimum(a, b) - reach, np.maximum(a, b) + reach
        near = (np.maximum(self.starts, self.stops) >= low) & (
            np.minimum(self.starts, self.stops) <= high
        )
        near = near.all(axis=1)
        p, q = self.starts[near], self.stops[near]
        best, spot = [math.inf, math.inf], a
        if not len(p):
            return (math.inf, math.inf), spot
        way, count = b - a, len(p)
        side_p, side_q = _cross(way, p - a), _cross(way, q - a)
        ends_a, ends_b = np.broadcast_to(a, p.shape), np.broadcast_to(b, p.shape)
        found = [_foot(p, ends_a, ends_b), _foot(q, ends_a, ends_b)]
        found += [(d, end) for end in (ends_a, ends_b) for d, _ in [_foot(end, p, q)]]
        far = np.array([d for d, _ in found])
        crossed = (side_p * side_q < 0) & (_cross(q - p, a - p) * _cross(q - p, b - p) < 0)
        far[:, crossed] = 0
        which = far.argmin(axis=0)
        far = far[which, np.arange(count)]
        for k, there in enumerate(((side_p >= 0) | (side_q >= 0), (side_p <= 0) | (side_q <= 0))):
            if there.any():
                i = int(np.where(there, far, np.inf).argmin())
                if far[i] < min(best):
                    spot = found[which[i]][1][i]
                best[k] = float(far[i])
        return (best[0], best[1]), spot


def _cross(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _foot(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distance to the segments from `a` to `b`, and the nearest places on them."""
    way = b - a
    size = (way**2).sum(axis=1)
    t = ((points - a) * way).sum(axis=1) / np.where(size > 0, size, 1)
    foot = a + np.clip(t, 0, 1)[:, None] * way
    return np.hypot(*(points - foot).T), foot


def _last_good(good: float, bad: float, fine: Callable[[float], bool]) -> float:
    while bad - good > FINE:
        middle = (good + bad) / 2
        good, bad = (middle, bad) if fine(middle) else (good, middle)
    return good


def _more(now: Left, then: Left) -> set[int]:
    """The first group that is joined `then` but not `now`."""
    old = [set(g) for g in now.joined]
    return next((set(g) for g in then.joined if not any(set(g) <= o for o in old)), set())


def _bridge(cuts: Cuts, good: float, bad: float, group: set[int]) -> tuple[set[int], tuple]:
    """Whose copper hangs together at `bad` but not at `good`, and the middle of the thread."""
    was, now = cuts.mask(good), cuts.mask(bad)
    label, thread = components(~was), components(was & ~now)
    row, column = np.nonzero(thread)
    touch: dict[int, set[tuple[int, int]]] = {}
    for down, right in ((0, 1), (1, 0), (0, -1), (-1, 0)):
        r = np.clip(row + down, 0, label.shape[0] - 1)
        c = np.clip(column + right, 0, label.shape[1] - 1)
        rows = np.column_stack([thread[row, column], label[r, c], cuts.copper.who[r, c]])
        for t, island, who in np.unique(rows[rows[:, 1] > 0], axis=0).tolist():
            touch.setdefault(t, set()).add((island, who))
    best = None
    for t, sides in touch.items():
        who = {w for _, w in sides}
        if len({i for i, _ in sides}) > 1 and who <= group and (not best or len(who) > 1):
            best = t, who
            if len(who) > 1:
                break
    if not best:
        return group, (None, None)
    here = thread[row, column] == best[0]
    x, y = (float(v[here].mean() + 0.5) * cuts.step for v in (column, row))
    # A thread to waste copper names one side only.
    return best[1] if len(best[1]) > 1 else group, (x, y)


def lower(cuts: Cuts, thick: float) -> tuple[Slip, list[int]]:
    """Down to where the cut leaves the copper, or a net stays joined before that."""
    most = max(cuts.deepest - thick, 0.0)
    if most <= HAIR:
        return Slip(by=0, what="through"), []
    lowest, now = cuts.left(cuts.deepest - HAIR), cuts.under(thick)
    if not _more(now, lowest):
        return Slip(by=most, what="through"), []
    good = _last_good(0, most, lambda h: not _more(now, cuts.left(thick + h)))
    fails = thick + min(good + FINE, most - HAIR)
    group = _more(now, cuts.left(fails))
    who, (x, y) = _bridge(cuts, thick + good, fails, group)
    # The grid does not see a thread until it is up to one cell wide.
    slope = 2 * math.tan(math.radians(cuts.tool.angle / 2))
    unseen = cuts.step / slope if cuts.tool.kind == "vbit" else 0.0
    return Slip(by=max(good - unseen, 0.0), what="joined", x=x, y=y), sorted(who)


def higher(
    cuts: Cuts, setup: Setup, thickness: float, tracks: list[Strip], limit: float
) -> tuple[Slip, list[int]]:
    """Up to where a track gets thinner than `limit`, falls apart, or the cut is too deep."""
    tool, deep = cuts.tool, cuts.deepest
    room = max(min(setup.limits()["depth"][1], thickness / 2) - deep, 0.0)
    top = min(room, setup.lift)
    slip = Slip(by=top, what="deep" if room <= setup.lift else "lift")
    if tool.kind == "flat" or not deep or not top:
        return slip, []
    slope = math.tan(math.radians(tool.angle / 2))
    thins, breaks, sure = [], [], top
    for strip in tracks:
        sides, spot = cuts.beside(strip, tool.width(deep + top) / 2)

        def rise(left: float, sides=sides, half=strip.width / 2) -> float:
            """How much higher the copper lies when `left` mm of this track remain."""
            radius = min((sum(sides) - left) / 2, min(sides) + half - left)
            return max((2 * radius - tool.diameter) / (2 * slope) - deep, 0.0)

        breaks.append((rise(0), strip.net, spot))
        # The grid breaks a sloping track that is narrower than a few cells.
        sure = min(sure, rise(3 * cuts.step))
        if not strip.thin:
            thins.append((rise(limit - 1e-3), strip.net, spot))
    thin = min(thins, default=(math.inf, "", None), key=lambda t: t[0])
    cut = min(breaks, default=(math.inf, "", None), key=lambda t: t[0])
    for (by, net, spot), what in ((thin, "thin"), (cut, "split")):
        if by < slip.by:
            slip = Slip(by=by, what=what, nets=[net or "no net"], x=spot[0], y=spot[1])
    if slip.what == "thin" and cut[0] < top:
        slip = slip.model_copy(update={"through": cut[0], "cut": cut[1] or "no net"})
    sure = cuts.rise = max(min(sure, slip.by) - HAIR, 0.0)
    if not sure:
        return slip, []
    now = cuts.left(0)

    def broken(h: float) -> tuple[str, list[int]]:
        then = cuts.left(-h)
        if gone := [i for i in then.gone if i not in now.gone]:
            return "lost", gone
        return "split", [i for i in then.split if i not in now.split]

    if not broken(sure)[1]:
        return slip, []
    good = _last_good(0, sure, lambda h: not broken(h)[1])
    what, who = broken(min(good + FINE, sure))
    return Slip(by=good, what=what), who


def down(value: float) -> str:
    return f"{math.floor(value * 100 + 1e-6) / 100:.2f}"


def sentences(level: Level, setup: Setup, limit: float) -> list[str]:
    low, high = level.lower, level.higher
    out = []
    out.append(
        f"the copper may lie at most {down(low.by)} mm lower or {down(high.by)} mm higher than "
        "where Z was set to zero"
    )
    if low.what == "joined":
        out.append(f"lower, {_few(low.nets)} stay joined first{_at(low)}")
    elif setup.depth <= setup.copper:
        out.append("the cut is not deeper than the copper, so no net is sure to be cut free")
    else:
        out.append("lower, the cut no longer goes through the copper and the nets stay joined")
    if high.what == "thin":
        text = f"higher, the track of {high.nets[0]}{_at(high)} gets thinner than {limit:g} mm"
        if high.through is not None:
            text += f"; from {down(high.through)} mm one of {high.cut} is cut through"
        out.append(text)
    elif high.what in ("split", "lost"):
        how = "cut through" if high.what == "split" else "milled away"
        out.append(f"higher, {_few(high.nets)} is {how} first{_at(high)}")
    elif high.what == "deep":
        out.append("higher, the cut gets deeper than freppy allows for this tool or board")
    else:
        out.append("higher, the fast moves touch the copper")
    return out


def _few(nets: list[str]) -> str:
    return ", ".join(nets[:4]) + (f" and {len(nets) - 4} more" if len(nets) > 4 else "")


def _at(slip: Slip) -> str:
    return "" if slip.x is None else f" at {slip.x:.2f}, {slip.y:.2f}"
