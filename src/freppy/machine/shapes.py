from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

from ..models import Board, Design, Pad

OUTER = ("F.Cu", "B.Cu")
_ALIASES = {"top": "F.Cu", "bottom": "B.Cu"}


def copper_layers(board: Board) -> list[str]:
    names = [_ALIASES.get(n, n) for n in board.layers]
    return [n for n in dict.fromkeys(names) if n.endswith(".Cu")] or list(OUTER)


def on_layers(names: Iterable[str], stack: list[str]) -> frozenset[str]:
    """Copper layers named by `names`, with KiCad wildcards expanded."""
    found: set[str] = set()
    for name in names:
        name = _ALIASES.get(name, name)
        if name == "*.Cu":
            found.update(stack)
        elif name == "F&B.Cu":
            found.update(OUTER)
        elif name.endswith(".Cu"):
            found.add(name)
    return frozenset(found)


@dataclass(frozen=True)
class Shape:
    """A core (point, line or polygon) grown by `radius`."""

    kind: str
    net: str | None
    points: tuple[tuple[float, float], ...]
    radius: float
    layers: frozenset[str]
    ref: str | None = None
    pin: str | None = None
    index: int = -1
    at: tuple[float, float] = field(default=(0.0, 0.0))

    @property
    def box(self) -> tuple[float, float, float, float]:
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        r = self.radius
        return min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r

    @property
    def label(self) -> str:
        if self.kind == "hole":
            return f"hole of {self.ref}" if self.ref else f"{self.net or 'unconnected'} via hole"
        if self.ref is not None:
            return f"{self.ref}.{self.pin}" if self.pin else f"{self.ref} pad"
        return f"{self.net or 'unconnected'} {self.kind}"


def _turned(pad: Pad, points) -> tuple[tuple[float, float], ...]:
    a = math.radians(pad.rotation)
    cos, sin = math.cos(a), math.sin(a)
    return tuple((pad.x + x * cos + y * sin, pad.y + y * cos - x * sin) for x, y in points)


def _rounded(width: float, height: float, corner: float):
    """Core points and radius of a centred rectangle with round corners."""
    r = min(corner, width / 2, height / 2)
    w, h = width / 2 - r, height / 2 - r
    if w < 1e-9 and h < 1e-9:
        return [(0.0, 0.0)], r
    if w < 1e-9 or h < 1e-9:
        return [(-w, -h), (w, h)], r
    return [(-w, -h), (w, -h), (w, h), (-w, h)], r


def pad_cores(pad: Pad) -> list[tuple[tuple[tuple[float, float], ...], float]]:
    """Copper of a pad in board coordinates, one core and radius per separate piece."""
    pieces = [(_turned(pad, loop), 0.0) for loop in pad.polygons if len(loop) > 2]
    if pieces:
        return pieces
    short = min(pad.width, pad.height)
    if pad.shape == "circle":
        local, radius = _rounded(short, short, short / 2)
    elif pad.shape in ("oval", "pill", "obround"):
        local, radius = _rounded(pad.width, pad.height, short / 2)
    else:
        local, radius = _rounded(pad.width, pad.height, max(pad.corner, 0))
    return [(_turned(pad, local), radius)]


def pad_hole(pad: Pad) -> tuple[tuple[tuple[float, float], ...], float]:
    dx, dy = pad.drill_offset
    local, radius = _rounded(pad.drill, pad.drill_height or pad.drill, 1e9)
    return _turned(pad, [(x + dx, y + dy) for x, y in local]), radius


def pad_ring(pad: Pad) -> float:
    """Thinnest copper around the hole; zero or less when the hole reaches the edge."""
    core, radius = pad_hole(pad)
    best = -math.inf
    for points, grow in pad_cores(pad):
        own = edges_of(points)
        hole = np.repeat(np.array(edges_of(core)[:1]), len(own), axis=0)
        d = float(segment_distance(np.array(own), hole).min())
        if len(points) > 2:
            d = d if _inside(points, *core[0]) else -d
        else:
            # The far end of a slot decides how deep it sits in a round-ended pad.
            d = -max(float(_to_segment(x, y, np.array(own)).min()) for x, y in core)
        best = max(best, d + grow - radius)
    return best


def pad_nets(design: Design) -> list[str | None]:
    """Net of each board pad, falling back to the netlist when the pad has none."""
    assert design.board
    by_node = {(n.ref, n.pin): net.name for net in design.nets for n in net.nodes}
    by_node |= {(p.ref, pin.number): pin.net for p in design.parts for pin in p.pins if pin.net}
    return [pad.net or by_node.get((pad.ref, pad.number)) for pad in design.board.pads]


def board_shapes(design: Design) -> list[Shape]:
    """Copper and unplated holes. Zones are left out: their fill changes with every edit."""
    board = design.board
    assert board
    stack = copper_layers(board)
    shapes = []
    for i, (pad, net) in enumerate(zip(board.pads, pad_nets(design), strict=True)):
        layers = on_layers(pad.layers, stack)
        at = (pad.x, pad.y)
        if layers and (pad.polygons or min(pad.width, pad.height) > 0):
            joined = not pad.drill or pad.plated
            spans = [layers] if joined else [frozenset([name]) for name in sorted(layers)]
            shapes += [
                Shape("pad", net, points, radius, span, pad.ref, pad.number, i, at)
                for span in spans
                for points, radius in pad_cores(pad)
            ]
        if pad.drill and not (layers and pad.plated):
            points, radius = pad_hole(pad)
            shapes.append(
                Shape("hole", None, points, radius, frozenset(stack), pad.ref, pad.number, i, at)
            )
    for i, t in enumerate(board.tracks):
        ends = ((t.x1, t.y1), (t.x2, t.y2))
        shapes.append(
            Shape("track", t.net, ends if ends[0] != ends[1] else ends[:1], t.width / 2,
                  on_layers([t.layer], stack), index=i,
                  at=((t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2))
        )
    for i, v in enumerate(board.vias):
        layers = on_layers(v.layers, stack) or frozenset(stack)
        shapes.append(
            Shape("via", v.net, ((v.x, v.y),), v.size / 2, layers, index=i, at=(v.x, v.y))
        )
    return shapes


def bores(design: Design) -> list[Shape]:
    """Plated holes with the net of their copper; unplated ones are in `board_shapes`."""
    board = design.board
    assert board
    stack = copper_layers(board)
    every = frozenset(stack)
    found = [
        Shape("hole", net, *pad_hole(pad), every, pad.ref, pad.number, i, (pad.x, pad.y))
        for i, (pad, net) in enumerate(zip(board.pads, pad_nets(design), strict=True))
        if pad.drill and pad.plated and on_layers(pad.layers, stack)
    ]
    return found + [
        Shape("hole", v.net, ((v.x, v.y),), v.drill / 2, on_layers(v.layers, stack) or every,
              index=i, at=(v.x, v.y))
        for i, v in enumerate(board.vias)
    ]  # fmt: skip


def keepouts(board: Board) -> list[Shape]:
    stack = copper_layers(board)
    return [
        Shape("keepout", None, tuple(map(tuple, z.polygon)), 0.0, on_layers(z.layers, stack),
              index=i, at=tuple(z.polygon[0]))
        for i, z in enumerate(board.zones)
        if z.keepout and len(z.polygon) > 2
    ]  # fmt: skip


def fills(board: Board) -> list[Shape]:
    """Saved zone copper, true only while nothing on the board has moved."""
    stack = copper_layers(board)
    return [
        Shape("fill", z.net, tuple(map(tuple, loop)), 0.0, on_layers([name], stack), index=i,
              at=tuple(loop[0]))
        for i, z in enumerate(board.zones)
        if not z.keepout
        for name, loops in z.filled.items()
        for loop in loops
        if len(loop) > 2
    ]  # fmt: skip


def edges_of(p) -> list[tuple[float, float, float, float]]:
    if len(p) == 1:
        return [(*p[0], *p[0])]
    if len(p) == 2:
        return [(*p[0], *p[1])]
    return [(*a, *b) for a, b in zip(p, p[1:] + p[:1], strict=True)]


def _to_segment(px, py, s):
    ax, ay, bx, by = s.T
    dx, dy = bx - ax, by - ay
    size = dx * dx + dy * dy
    t = np.clip(((px - ax) * dx + (py - ay) * dy) / np.where(size > 0, size, 1), 0, 1)
    return np.hypot(px - ax - t * dx, py - ay - t * dy)


def segment_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Row by row distance between segments given as (n, 4) arrays."""
    near = np.minimum.reduce(
        [
            _to_segment(a[:, 0], a[:, 1], b),
            _to_segment(a[:, 2], a[:, 3], b),
            _to_segment(b[:, 0], b[:, 1], a),
            _to_segment(b[:, 2], b[:, 3], a),
        ]
    )

    def side(s, px, py):
        return (s[:, 2] - s[:, 0]) * (py - s[:, 1]) - (s[:, 3] - s[:, 1]) * (px - s[:, 0])

    crosses = (side(a, b[:, 0], b[:, 1]) * side(a, b[:, 2], b[:, 3]) < 0) & (
        side(b, a[:, 0], a[:, 1]) * side(b, a[:, 2], a[:, 3]) < 0
    )
    return np.where(crosses, 0.0, near)


def _inside(points, x: float, y: float) -> bool:
    inside = False
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1], strict=True):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def close_pairs(shapes: list[Shape], limit: float, want=None) -> list[tuple[int, int, float]]:
    """Pairs on a shared layer whose copper is nearer than `limit`; overlap is zero or less."""
    if len(shapes) < 2:
        return []
    boxes = np.array([s.box for s in shapes])
    names = sorted({n for s in shapes for n in s.layers})
    bits = np.array([sum(1 << names.index(n) for n in s.layers) for s in shapes])
    order = np.argsort(boxes[:, 0], kind="stable")
    left = boxes[order, 0]
    pairs = []
    for rank, i in enumerate(order.tolist()):
        stop = np.searchsorted(left, boxes[i, 2] + limit, side="right")
        others = order[rank + 1 : stop]
        others = others[
            (boxes[others, 1] < boxes[i, 3] + limit)
            & (boxes[others, 3] > boxes[i, 1] - limit)
            & ((bits[others] & bits[i]) != 0)
        ]
        for j in others.tolist():
            pair = (i, j) if i < j else (j, i)
            if want is None or want(shapes[pair[0]], shapes[pair[1]]):
                pairs.append(pair)
    if not pairs:
        return []
    pairs.sort()
    edges = [edges_of(s.points) for s in shapes]
    rows_a, rows_b, owner = [], [], []
    for k, (i, j) in enumerate(pairs):
        for a in edges[i]:
            for b in edges[j]:
                rows_a.append(a)
                rows_b.append(b)
                owner.append(k)
    core = np.full(len(pairs), np.inf)
    np.minimum.at(core, np.array(owner), segment_distance(np.array(rows_a), np.array(rows_b)))
    found = []
    for (i, j), d in zip(pairs, core.tolist(), strict=True):
        a, b = shapes[i], shapes[j]
        if d > 0 and (
            (len(a.points) > 2 and _inside(a.points, *b.points[0]))
            or (len(b.points) > 2 and _inside(b.points, *a.points[0]))
        ):
            d = 0.0
        d -= a.radius + b.radius
        if d < limit:
            found.append((i, j, d))
    return found


def outline_edges(board: Board) -> np.ndarray:
    rows = [
        (*a, *b)
        for loop in board.outline
        if len(loop) > 1
        for a, b in zip(loop, loop[1:] + loop[:1], strict=True)
    ]
    return np.array(rows, float).reshape(-1, 4)


def inside_outline(edges: np.ndarray, x, y) -> np.ndarray:
    """Even-odd test, so inner loops count as cut-outs."""
    x, y = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(y, float))
    inside = np.zeros(x.shape, bool)
    for ax, ay, bx, by in edges:
        if ay == by:
            continue
        spans = (ay > y) != (by > y)
        inside ^= spans & (x < (bx - ax) * (y - ay) / (by - ay) + ax)
    return inside


def edge_distances(shapes: list[Shape], edges: np.ndarray) -> list[float]:
    """Copper to board edge; negative when the copper reaches past the edge."""
    found = []
    for shape in shapes:
        own = np.array(edges_of(shape.points))
        a = np.repeat(own, len(edges), axis=0)
        b = np.tile(edges, (len(own), 1))
        d = float(segment_distance(a, b).min())
        if not inside_outline(edges, *shape.points[0])[0]:
            d = -d
        found.append(d - shape.radius)
    return found


def groups(shapes: list[Shape]) -> list[int]:
    """Connected-copper group of each shape, joining only copper of one net."""
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_net = defaultdict(list)
    for i, s in enumerate(shapes):
        if s.net is not None and s.kind != "hole":
            by_net[s.net].append(i)
    for members in by_net.values():
        subset = [shapes[i] for i in members]
        for a, b, _ in close_pairs(subset, 1e-6):
            parent[find(members[a])] = find(members[b])
    # Separate pieces of one plated pad are one terminal.
    pads: dict[tuple, int] = {}
    for i, s in enumerate(shapes):
        if s.kind == "pad":
            parent[find(i)] = find(pads.setdefault((s.index, s.layers), i))
    return [find(i) for i in range(len(shapes))]
