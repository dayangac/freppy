from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import cached_property

import numpy as np

from ...models import Pad, PartShape
from ...parts import outline as o

FINE = 0.0005
NEAR = 1e-6
HAIR = 1e-4
CELLS = 4_000_000
STEP = 0.05
SAMPLES = 1500

Loop = list[tuple[float, float]]


def fine_arc(centre, radius: float, first: float, sweep: float) -> Loop:
    """Points on an arc with chords within FINE of it. Angles in radians."""
    if radius <= 0:
        return [centre]
    step = 2 * math.acos(max(1 - FINE / radius, 0.5))
    n = max(2, math.ceil(abs(sweep) / step))
    angles = [first + sweep * i / n for i in range(n + 1)]
    return [(centre[0] + radius * math.cos(a), centre[1] + radius * math.sin(a)) for a in angles]


def fine_rect(width: float, height: float, radius: float = 0) -> Loop:
    w, h = width / 2, height / 2
    r = min(max(radius, 0), w, h)
    if r <= NEAR:
        return [(-w, -h), (w, -h), (w, h), (-w, h)]
    points: Loop = []
    for i, (sx, sy) in enumerate(((1, -1), (1, 1), (-1, 1), (-1, -1))):
        points += fine_arc((sx * (w - r), sy * (h - r)), r, (i - 1) * math.pi / 2, math.pi / 2)
    return points


def moved(loop: Loop, x: float, y: float, degrees: float) -> Loop:
    return [(x + a, y + b) for a, b in (o.turn(*p, degrees) for p in loop)]


@dataclass(frozen=True)
class Hole:
    x: float
    y: float
    width: float
    height: float
    angle: float = 0

    @property
    def round(self) -> bool:
        return abs(self.width - self.height) < NEAR

    @cached_property
    def loop(self) -> Loop:
        short = min(self.width, self.height) / 2
        return moved(fine_rect(self.width, self.height, short), self.x, self.y, self.angle)


@dataclass(frozen=True)
class Land:
    """One pad as plain geometry. Each region is a set of loops filled by the even-odd rule;
    the copper is the union of all regions. `openings` names the mask and paste layers."""

    number: str
    regions: tuple[tuple[tuple[tuple[float, float], ...], ...], ...] = ()
    sides: frozenset[str] = frozenset()
    hole: Hole | None = None
    plated: bool = True
    openings: frozenset[str] = frozenset()

    @cached_property
    def edge(self) -> np.ndarray:
        return boundary(self.regions)

    @cached_property
    def centre(self) -> tuple[float, float]:
        if not self.regions:
            return (self.hole.x, self.hole.y) if self.hole else (0.0, 0.0)
        x0, y0, x1, y1 = o.box([p for r in self.regions for loop in r for p in loop])
        return (x0 + x1) / 2, (y0 + y1) / 2


def region(loops) -> tuple:
    return tuple(tuple((float(x), float(y)) for x, y in loop) for loop in loops)


def sides_of(layers: list[str]) -> frozenset[str]:
    found = set()
    for name in layers:
        if name == "*.Cu" or name == "F&B.Cu":
            found |= {"F", "B"}
        elif name.endswith(".Cu"):
            found.add(name[:-3])
    return frozenset("FB") if found >= {"F", "B"} else frozenset(found)


def openings_of(layers: list[str]) -> frozenset[str]:
    found = set()
    for name in layers:
        side, _, kind = name.partition(".")
        if kind in ("Mask", "Paste"):
            found |= {f"{s}.{kind}" for s in ("FB" if side in ("*", "F&B") else side)}
    return frozenset(found)


def bare(pad: Pad) -> bool:
    """A hole without a ring: its pad is no larger than the drill."""
    size = max(pad.drill or 0, pad.drill_height or 0)
    return bool(pad.drill) and not pad.plated and max(pad.width, pad.height) <= size + NEAR


def _around(loop: Loop) -> float:
    return sum(math.dist(a, b) for a, b in zip(loop, loop[1:] + loop[:1], strict=True))


def without_hairs(shape: PartShape) -> PartShape:
    """KiCad pads may be drawn with a pen of 0.0001 mm: no copper, only tangled outlines.
    Only for sources. A file that is read back is compared as it is."""
    pads = []
    for pad in shape.pads:
        loops = [q for q in pad.polygons if o.area(q) > HAIR * _around(q)]
        keep = not loops or len(loops) == len(pad.polygons)
        pads.append(pad if keep else pad.model_copy(update={"polygons": loops}))
    return shape.model_copy(update={"pads": pads})


def pad_regions(pad: Pad) -> tuple:
    loops = pad.polygons or [fine_rect(pad.width, pad.height, pad.corner)]
    return tuple(region([moved(loop, pad.x, pad.y, pad.rotation)]) for loop in loops)


def hole_of(pad: Pad) -> Hole | None:
    if not pad.drill:
        return None
    dx, dy = o.turn(*pad.drill_offset, pad.rotation)
    return Hole(
        pad.x + dx, pad.y + dy, pad.drill, pad.drill_height or pad.drill, pad.rotation % 360
    )


def land_of(pad: Pad) -> Land:
    sides = frozenset() if bare(pad) and not pad.polygons else sides_of(pad.layers)
    keep = sides or not pad.drill
    return Land(
        pad.number, pad_regions(pad) if keep else (), sides, hole_of(pad), pad.plated,
        openings_of(pad.layers),
    )  # fmt: skip


def lands_of(shape: PartShape) -> list[Land]:
    return [land_of(p) for p in shape.pads]


def _segments(loop) -> np.ndarray:
    p = np.asarray(loop, float)
    # Points go, not segments: a dropped segment would leave the loop open.
    p = p[np.hypot(*(p - np.roll(p, 1, axis=0)).T) > 1e-9]
    return np.hstack([p, np.roll(p, -1, axis=0)])


def covered(regions, points: np.ndarray) -> np.ndarray:
    """Whether each point lies in any region."""
    inside = np.zeros(len(points), bool)
    for loops in regions:
        rows = [r for loop in loops if len(loop) > 2 and len(r := _segments(loop))]
        if not rows:
            continue
        x1, y1, x2, y2 = np.concatenate(rows).T
        step = max(1, CELLS // len(x1))
        for at in range(0, len(points), step):
            x, y = points[at : at + step].T[:, :, None]
            spans = (y1 > y) != (y2 > y)
            with np.errstate(divide="ignore", invalid="ignore"):
                cut = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            inside[at : at + step] |= (spans & (x < cut)).sum(axis=1) % 2 == 1
    return inside


def _cuts(s: np.ndarray) -> list[np.ndarray]:
    """Where other segments cross or touch each segment, as fractions of its length."""
    a, d = s[:, :2], s[:, 2:] - s[:, :2]
    size = (d**2).sum(axis=1)
    found = []
    ends = np.unique(np.round(np.concatenate([s[:, :2], s[:, 2:]]), 9), axis=0)
    for i in range(len(s)):
        cross = d[i, 0] * d[:, 1] - d[i, 1] * d[:, 0]
        w = a - a[i]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[:, 0] * d[:, 1] - w[:, 1] * d[:, 0]) / cross
            u = (w[:, 0] * d[i, 1] - w[:, 1] * d[i, 0]) / cross
        hit = (np.abs(cross) > 1e-12) & (t > 0) & (t < 1) & (u > -NEAR) & (u < 1 + NEAR)
        v = ends - a[i]
        along = (v @ d[i]) / size[i]
        off = np.abs(v[:, 0] * d[i, 1] - v[:, 1] * d[i, 0]) / math.sqrt(size[i])
        on = (off < NEAR) & (along > 0) & (along < 1)
        found.append(np.unique(np.concatenate([[0.0, 1.0], t[hit], along[on]])))
    return found


def boundary(regions) -> np.ndarray:
    """The outer edge of the union as segments x1, y1, x2, y2. Seams inside it are left out."""
    rows = [_segments(loop) for loops in regions for loop in loops if len(loop) > 2]
    if not rows:
        return np.empty((0, 4))
    s = np.concatenate(rows)
    if len(rows) == 1 and len(np.unique(np.round(s[:, :2], 7), axis=0)) == len(s):
        return s
    pieces = []
    for row, cuts in zip(s, _cuts(s), strict=True):
        ends = row[:2] + cuts[:, None] * (row[2:] - row[:2])
        pieces.append(np.hstack([ends[:-1], ends[1:]]))
    p = np.concatenate(pieces)
    d = p[:, 2:] - p[:, :2]
    length = np.hypot(*d.T)
    p, d, length = p[length > 1e-7], d[length > 1e-7], length[length > 1e-7]
    middle = (p[:, :2] + p[:, 2:]) / 2
    side = np.stack([d[:, 1], -d[:, 0]], axis=1) / length[:, None] * 2e-6
    left, right = covered(regions, middle + side), covered(regions, middle - side)
    kept = p[left != right]
    # Two loops that share an edge would give it twice.
    ordered = np.where((kept[:, :1] < kept[:, 2:3]) | ((kept[:, :1] == kept[:, 2:3])
                       & (kept[:, 1:2] < kept[:, 3:4])), kept, kept[:, [2, 3, 0, 1]])  # fmt: skip
    return kept[np.unique(np.round(ordered, 6), axis=0, return_index=True)[1]]


def _away(points: np.ndarray, edge: np.ndarray) -> np.ndarray:
    """Distance from each point to the nearest segment."""
    a, d = edge[:, :2], edge[:, 2:] - edge[:, :2]
    size = np.maximum((d**2).sum(axis=1), 1e-18)
    out = np.empty(len(points))
    step = max(1, CELLS // len(edge))
    for at in range(0, len(points), step):
        w = points[at : at + step, None] - a
        t = np.clip((w * d).sum(axis=2) / size, 0, 1)
        out[at : at + step] = np.sqrt(((w - t[:, :, None] * d) ** 2).sum(axis=2).min(axis=1))
    return out


def _samples(edge: np.ndarray) -> np.ndarray:
    length = np.hypot(edge[:, 2] - edge[:, 0], edge[:, 3] - edge[:, 1])
    step = max(STEP, float(length.sum()) / SAMPLES)
    n = np.maximum(np.ceil(length / step).astype(int), 1)
    index = np.repeat(np.arange(len(edge)), n)
    t = (np.arange(len(index)) - np.repeat(np.cumsum(n) - n, n)) / n[index]
    e = edge[index]
    return np.concatenate([e[:, :2] + t[:, None] * (e[:, 2:] - e[:, :2]), edge[:, 2:]])


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """The largest distance from one outline to the other, both ways."""
    if not len(a) or not len(b):
        return 0.0 if len(a) == len(b) else math.inf
    if a.shape == b.shape and np.abs(a - b).max() < 1e-7:
        return 0.0
    return float(max(_away(_samples(a), b).max(), _away(_samples(b), a).max()))


def merged(regions) -> list[Loop]:
    """The union as closed loops that neither cross nor overlap; holes are loops too."""
    if len(regions) == 1 and len(regions[0]) == 1:
        return [list(regions[0][0])]
    edge = boundary(regions)
    ends = np.concatenate([edge[:, :2], edge[:, 2:]])
    ids = _same(ends.tolist())
    half = len(edge)
    at: dict[int, list[int]] = {}
    for i in range(half):
        at.setdefault(ids[i], []).append(i)
        at.setdefault(ids[half + i], []).append(i)
    free = set(range(half))
    loops = []
    while free:
        i = min(free)
        free.discard(i)
        start, here = ids[i], ids[half + i]
        chain = [tuple(ends[i].tolist()), tuple(ends[half + i].tolist())]
        while here != start:
            i = next((k for k in at[here] if k in free), None)
            if i is None:
                raise ValueError("the outline does not close")
            free.discard(i)
            flip = ids[half + i] == here
            here = ids[i] if flip else ids[half + i]
            chain.append(tuple(ends[i if flip else half + i].tolist()))
        if len(chain) > 3:
            loops.append(chain[:-1])
    return loops


def _same(points: list) -> list[int]:
    """One number for all points that lie within 3 nanometres of each other."""
    cells: dict[tuple[int, int], list[tuple[float, float, int]]] = {}
    ids, reach = [], 3e-6
    for x, y in points:
        cx, cy = math.floor(x / reach), math.floor(y / reach)
        near = (
            q for i in (cx - 1, cx, cx + 1) for j in (cy - 1, cy, cy + 1)
            for q in cells.get((i, j), ()) if math.hypot(q[0] - x, q[1] - y) < reach
        )  # fmt: skip
        if found := next(near, None):
            ids.append(found[2])
            continue
        ids.append(len(points) + len(ids))
        cells.setdefault((cx, cy), []).append((x, y, ids[-1]))
    return ids


def solid(loops: list[Loop]) -> list[Loop]:
    """Even-odd loops as separate solid ones; an opening is joined to its outline by a seam."""
    from ...ingest.geometry import cut_holes

    if len(loops) < 2:
        return loops
    around = [
        [k for k, q in enumerate(loops) if k != i and _within(loop, q)]
        for i, loop in enumerate(loops)
    ]
    out = []
    for i, loop in enumerate(loops):
        if len(around[i]) % 2 == 0:
            holes = [q for k, q in enumerate(loops)
                     if len(around[k]) == len(around[i]) + 1 and i in around[k]]  # fmt: skip
            out.append(cut_holes(loop, holes) if holes else loop)
    return out


def _within(loop: Loop, other: Loop) -> bool:
    """Loops never cross here, but may touch, so most corners decide."""
    points = np.array(loop[:: max(1, len(loop) // 9)])
    return covered((region([other]),), points).mean() > 0.5


def natural(number: str) -> list:
    return [(p.isdigit(), int(p) if p.isdigit() else 0, p) for p in re.split(r"(\d+)", number) if p]
