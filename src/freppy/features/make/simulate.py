from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .raster import components, sweep
from .setup import Tool

WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
RML = re.compile(r"(PA|PU|VS|!VZ|!PZ|!MC|Z)((?:-?\d+(?:\.\d+)?(?:,-?\d+(?:\.\d+)?)*)?)")


class BadFile(ValueError):
    pass


@dataclass(frozen=True)
class Moves:
    """What a file makes the machine do, in millimetres, read back from its text."""

    points: np.ndarray
    fast: np.ndarray
    spinning: np.ndarray
    speed: np.ndarray


@dataclass
class _Tape:
    rows: list = field(default_factory=lambda: [(0.0, 0.0, np.inf, True, False, 0.0)])

    def go(self, x, y, z, fast, spin, speed):
        self.rows.append((x, y, z, fast, spin, speed))

    def done(self) -> Moves:
        table = np.array(self.rows, float)
        return Moves(table[:, :3], table[1:, 3] > 0, table[1:, 4] > 0, table[1:, 5])


def read_gcode(text: str) -> Moves:
    tape, now = _Tape(), {"X": 0.0, "Y": 0.0, "Z": np.inf}
    motion, on, turns, feed, ended = None, False, 0.0, 0.0, False
    ready = set()
    for number, line in enumerate(text.splitlines(), 1):
        code = re.sub(r"\([^()]*\)", "", line).strip()
        if not code:
            continue
        if ended:
            raise BadFile(f"line {number}: text after the end")
        words = WORD.findall(code)
        if re.sub(r"\s", "", WORD.sub("", code)):
            raise BadFile(f"line {number}: cannot read {code!r}")
        dwell, target = False, {}
        for letter, value in words:
            v = float(value)
            if letter == "G" and v in (0, 1):
                motion = int(v)
            elif letter == "G" and v in (17, 21, 90, 94, 54):
                ready.add(int(v))
            elif letter == "G" and v == 4:
                dwell = True
            elif letter == "M" and v in (3, 5, 30):
                on, ended = v == 3, v == 30
            elif letter == "F":
                feed = v
            elif letter in "XYZ":
                target[letter] = v
            elif letter == "S":
                turns = v
            elif letter != "P":
                raise BadFile(f"line {number}: {letter}{value} is not expected here")
        if target and not dwell:
            if motion is None or not {17, 21, 90, 94} <= ready:
                raise BadFile(f"line {number}: moves before units and modes are set")
            if motion == 1 and feed <= 0:
                raise BadFile(f"line {number}: a cut without a feed")
            now |= target
            tape.go(now["X"], now["Y"], now["Z"], motion == 0, on and turns > 0, feed / 60)
    if not ended:
        raise BadFile("the file has no end")
    return tape.done()


def read_rml(text: str) -> Moves:
    tape, x, y, z = _Tape(), 0.0, 0.0, np.inf
    absolute, spin, speed, up = False, False, 0.0, None
    for part in filter(None, re.split(r"[;\s]+", text)):
        found = RML.fullmatch(part)
        if not found:
            raise BadFile(f"cannot read {part!r}")
        name, given = found[1], [float(v) for v in found[2].split(",") if v]
        if name == "PA":
            absolute = True
        elif name == "!VZ":
            speed = given[0]
        elif name == "!PZ":
            if given[0] > 0 or given[1] < 0:
                raise BadFile("the tool-up height lies below the surface")
            up = given[1] / 100
        elif name == "!MC":
            spin = given[0] != 0
        elif name in ("PU", "Z"):
            if not absolute or up is None:
                raise BadFile("moves before the modes are set")
            if len(given) != (2 if name == "PU" else 3):
                raise BadFile(f"{part!r} has the wrong number of values")
            if name == "PU":
                # The tool rises first and then travels, see PU/PD in the RML-1 guide.
                tape.go(x, y, up, True, spin, 0)
                x, y, z = given[0] / 100, given[1] / 100, up
                tape.go(x, y, z, True, spin, 0)
            else:
                x, y, z = (v / 100 for v in given)
                tape.go(x, y, z, False, spin, speed)
    return tape.done()


def read(text: str, form: str) -> Moves:
    return read_gcode(text) if form == "gcode" else read_rml(text)


def dangers(
    moves: Moves, size: tuple[float, float], deepest: float, fastest: float = np.inf
) -> list[str]:
    """What must never happen, whatever the board."""
    p, out = moves.points, []
    low = np.minimum(p[:-1, 2], p[1:, 2])
    travel = np.hypot(*np.diff(p[:, :2], axis=0).T) > 0
    if (moves.fast & travel & (low <= 0)).any():
        out.append("a fast move runs through the material")
    if (~moves.spinning & (p[1:, 2] <= 0)).any():
        out.append("the tool enters the material without the spindle")
    if (p[1:, 2] < -deepest - 0.006).any():
        out.append("a cut is deeper than asked for")
    # Files round their speeds to 0.1 mm/s.
    if (~moves.fast & (moves.speed > fastest + 0.06)).any():
        out.append("a cut is faster than the tool allows")
    x, y = p[:, 0], p[:, 1]
    if min(x.min(), y.min()) < -0.006 or x.max() > size[0] + 0.006 or y.max() > size[1] + 0.006:
        out.append("a move leaves the job")
    return out


def removed(
    moves: Moves, tool: Tool, step: float, origin: tuple[float, float], shape: tuple[int, int],
    level: float = 0.0,
) -> np.ndarray:  # fmt: skip
    """Cells in machine coordinates, y up, whose material at depth `level` is gone."""
    gone = np.zeros(shape, bool)
    radii = np.array([tool.width(d) / 2 if d > 1e-9 else 0.0 for d in depths(moves) - level])
    sweep(gone, moves.points[:, :2], radii, step, origin)
    return gone


def depths(moves: Moves) -> np.ndarray:
    """How deep each move cuts below zero."""
    p = moves.points
    deep = np.where(np.isfinite(p[:, 2]), -p[:, 2], -np.inf)
    # A move along a slope is taken at its shallow end, a plunge at its deep end.
    still = (p[:-1, :2] == p[1:, :2]).all(axis=1)
    return np.where(still, deep[1:], np.minimum(deep[:-1], deep[1:]))


@dataclass(frozen=True)
class Left:
    """What one cut does to the conductors: groups that stay joined, and those in more pieces."""

    joined: tuple[tuple[int, ...], ...]
    split: tuple[int, ...]
    gone: tuple[int, ...]


@dataclass(frozen=True)
class Verdict:
    """`joined` lists groups of conductors that stay connected, `split` those that fell apart,
    compared with the copper before milling, where `apart` lay in pieces already. `bitten` is the
    depth of the deepest cut into copper in mm."""

    joined: tuple[tuple[int, ...], ...]
    split: tuple[int, ...]
    gone: tuple[int, ...]
    bitten: float
    ok: int
    total: int
    apart: tuple[int, ...] = ()


class Copper:
    """The copper of one side and its islands before and after a cut. `near`, the distance to
    copper, and `who` lie on the cells of a cut."""

    def __init__(self, near: np.ndarray, who: np.ndarray, count: int, step: float):
        self.near, self.who, self.count = near, who, count
        self.mask = near <= 0
        self.crumb = max(4, 0.01 / step**2)
        self.label = components(self.mask)
        self.before, _ = _islands(self.label, self.mask, who, count, self.crumb)
        self.live = [i for i in range(count) if self.before[i]]
        self.had = _groups(self.before)

    def after(self, cut: np.ndarray) -> Left:
        found, many = _islands(components(~cut), self.mask & ~cut, self.who, self.count, self.crumb)
        return Left(
            tuple(g for g in _groups(found) if not any(set(g) <= set(old) for old in self.had)),
            tuple(i for i in self.live if len(found[i]) > len(self.before[i])),
            tuple(i for i in self.live if not many[i]),
        )

    def judge(self, under: Left, face: Left, cut: np.ndarray, links=()) -> Verdict:
        """Nets are cut free at the underside of the copper, `under`. Damage counts at its
        surface, `face`, where `cut` is widest. `links` are pairs of cells (row, column) that a
        soldered wire connects."""
        bad = {i for g in under.joined for i in g} | {*face.split, *face.gone}
        label = self.label
        wires = [(int(label[a]), int(label[b])) for a, b in links if label[a] and label[b]]
        return Verdict(
            under.joined, face.split, face.gone,
            bitten=abs(float(self.near[self.mask & cut].min(initial=0))),
            ok=sum(i not in bad for i in self.live), total=len(self.live),
            apart=tuple(i for i in self.live if _pieces(self.before[i], wires) > 1),
        )  # fmt: skip


def _pieces(islands: set[int], wires: list[tuple[int, int]]) -> int:
    group = {i: i for i in islands}
    for a, b in wires:
        if a in group and b in group:
            old, new = group[a], group[b]
            group = {i: new if g == old else g for i, g in group.items()}
    return len(set(group.values()))


def _islands(label, mask, who, count, crumb):
    """For every conductor the islands that hold more than a crumb of it."""
    each = int(label.max()) + 1
    cells = np.flatnonzero(mask)
    pair = who.ravel()[cells].astype(np.int64) * each + label.ravel()[cells]
    size = np.bincount(pair)
    key = np.flatnonzero(size)
    size = size[key]
    found = [set() for _ in range(count)]
    many = [0] * count
    for k, n in zip(key.tolist(), size.tolist(), strict=True):
        i, island = divmod(k, each)
        many[i] += n
        if n >= crumb:
            found[i].add(island)
    return found, many


def _groups(found: list[set[int]]) -> list[tuple[int, ...]]:
    groups: list[tuple[set[int], set[int]]] = []
    for i, islands in enumerate(found):
        if not islands:
            continue
        members, all_ = {i}, set(islands)
        rest = []
        for who, where in groups:
            if where & all_:
                members |= who
                all_ |= where
            else:
                rest.append((who, where))
        groups = [*rest, (members, all_)]
    return [tuple(sorted(who)) for who, _ in groups if len(who) > 1]
