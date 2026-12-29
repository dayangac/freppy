from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

import numpy as np

from ..models import Board, Design, Pad

OUTER = ("F.Cu", "B.Cu")
# Above this, whole-array tests beat a loop over the edges.
MANY_EDGES = 24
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


def through(names: Iterable[str], stack: list[str]) -> frozenset[str]:
    """Every layer a via passes, given the ends of its hole or all of its layers."""
    at = [i for i, name in enumerate(stack) if name in on_layers(names, stack)]
    return frozenset(stack[at[0] : at[-1] + 1] if at else stack)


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
        own = np.array(edges_of(points), float)
        hole = np.repeat(np.array(edges_of(core)[:1]), len(own), axis=0)
        d = float(segment_distance(own, hole).min())
        if len(points) > 2:
            d = d if _inside(own, *core[0]) else -d
        else:
            # The far end of a slot decides how deep it sits in a round-ended pad.
            d = -max(float(_to_segment(x, y, own).min()) for x, y in core)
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
        layers = through(v.layers, stack)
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
        Shape("hole", v.net, ((v.x, v.y),), v.drill / 2, through(v.layers, stack),
              index=i, at=(v.x, v.y))
        for i, v in enumerate(board.vias)
    ]  # fmt: skip


def _clip(points: list[tuple[float, float]], a, b) -> list[tuple[float, float]]:
    """The part of a polygon that is nearer to point `a` than to point `b`."""
    nx, ny = b[0] - a[0], b[1] - a[1]
    limit = (b[0] ** 2 + b[1] ** 2 - a[0] ** 2 - a[1] ** 2) / 2
    side = [x * nx + y * ny - limit for x, y in points]
    kept = []
    for i, (p, d) in enumerate(zip(points, side, strict=True)):
        q, e = points[i - 1], side[i - 1]
        if d * e < 0:
            t = e / (e - d)
            kept.append((q[0] + t * (p[0] - q[0]), q[1] + t * (p[1] - q[1])))
        if d <= 0:
            kept.append(p)
    return kept


def drawings(design: Design) -> list[Shape]:
    """Copper drawn as graphics, with the net of the pads that its own part joins to it.

    A net tie touches pads of several nets, so it is divided between them half way.
    """
    board = design.board
    assert board
    stack = copper_layers(board)
    drawn = [
        Shape("drawing", c.net or None, tuple(map(tuple, c.polygon)), 0.0,
              on_layers([c.layer], stack), c.ref or None, None, i, tuple(c.polygon[0]))
        for i, c in enumerate(board.copper)
        if len(c.polygon) > 2
    ]  # fmt: skip
    refs = {s.ref for s in drawn if s.ref and s.net is None}
    if not refs:
        return drawn
    pads = [s for s in board_shapes(design) if s.kind == "pad" and s.ref in refs and s.net]
    both = drawn + pads
    n = len(drawn)
    near: dict[int, set[int]] = defaultdict(set)
    for i, j, _ in close_pairs(both, 1e-5, lambda a, b: a.kind == "drawing" and a.ref == b.ref):
        if both[i].ref:
            near[i].add(j)
            if j < n:
                near[j].add(i)
    found = []
    for i, shape in enumerate(drawn):
        if shape.net or not shape.ref:
            found.append(shape)
            continue
        seen, todo = {i}, [i]
        while todo:
            for j in near[todo.pop()] - seen:
                seen.add(j)
                if j < n:
                    todo.append(j)
        touched = [both[j] for j in sorted(seen) if j >= n]
        nets = {p.net for p in touched}
        if len(nets) < 2:
            found.append(replace(shape, net=min(nets, default=None)))
            continue
        for pad in touched:
            points = list(shape.points)
            for other in touched:
                if other.net != pad.net and len(points) > 2:
                    points = _clip(points, pad.at, other.at)
            if len(points) > 2:
                found.append(replace(shape, net=pad.net, points=tuple(points), at=points[0]))
    return found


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


def _inside(edges: np.ndarray, x: float, y: float) -> bool:
    if len(edges) > MANY_EDGES:
        ax, ay, bx, by = edges[(edges[:, 1] > y) != (edges[:, 3] > y)].T
        return bool(np.count_nonzero(x < (bx - ax) * (y - ay) / (by - ay) + ax) % 2)
    inside = False
    for ax, ay, bx, by in edges.tolist():
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def _span(edges: np.ndarray) -> tuple[np.ndarray, ...]:
    """Lowest x and y, then highest x and y, of each edge."""
    ax, ay, bx, by = edges.T
    return np.minimum(ax, bx), np.minimum(ay, by), np.maximum(ax, bx), np.maximum(ay, by)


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
    edges = [np.array(edges_of(s.points), float) for s in shapes]
    spans = [_span(e) if len(e) > MANY_EDGES else None for e in edges]
    pieces, sizes = [], []
    for i, j in pairs:
        reach = limit + shapes[i].radius + shapes[j].radius
        for k, other in ((i, j), (j, i)):
            part = edges[k]
            if spans[k] is not None:
                # Edges out of reach of the other box cannot give a distance below the limit.
                x0, y0, x1, y1 = boxes[other]
                low_x, low_y, high_x, high_y = spans[k]
                part = part[
                    (low_x < x1 + reach) & (high_x > x0 - reach)
                    & (low_y < y1 + reach) & (high_y > y0 - reach)
                ]  # fmt: skip
            pieces.append(part)
            sizes.append(len(part))
    rows = np.concatenate(pieces)
    sizes = np.array(sizes)
    starts = np.cumsum(sizes) - sizes
    # Every edge of the first shape against every edge of the second.
    many = sizes[::2] * sizes[1::2]
    firsts = np.cumsum(many) - many
    core = np.full(len(pairs), np.inf)
    some = np.flatnonzero(many)
    for part in np.array_split(some, 1 + int(many.sum()) // 2_000_000):
        if not len(part):
            continue
        owner = np.repeat(part, many[part])
        k = np.arange(len(owner)) - (firsts[owner] - firsts[part[0]])
        a = rows[starts[2 * owner] + k // sizes[2 * owner + 1]]
        b = rows[starts[2 * owner + 1] + k % sizes[2 * owner + 1]]
        core[part] = np.minimum.reduceat(segment_distance(a, b), firsts[part] - firsts[part[0]])
    found = []
    for (i, j), d in zip(pairs, core.tolist(), strict=True):
        a, b = shapes[i], shapes[j]
        if d > 0 and (
            (len(a.points) > 2 and _inside(edges[i], *b.points[0]))
            or (len(b.points) > 2 and _inside(edges[j], *a.points[0]))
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
        if not _inside(edges, *shape.points[0]):
            d = -d
        found.append(d - shape.radius)
    return found


def ties(design: Design) -> dict[tuple[str, str], tuple[str, int]]:
    """Pads that their own part joins, by reference and number, with a key for each group."""
    return {
        (part.ref, number): (part.ref, i)
        for part in design.parts
        for i, numbers in enumerate(part.joined)
        for number in numbers
    }


def groups(shapes: list[Shape], tied: dict[tuple[str, str], tuple[str, int]] | None = None):
    """Connected-copper group of each shape, joining only copper of one net.

    `tied` comes from `ties`: pads that a part joins by itself, such as the ends of a wire link.
    """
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
            if tied and s.net is not None and (s.ref, s.pin) in tied:
                parent[find(i)] = find(pads.setdefault((*tied[s.ref, s.pin], s.net), i))
    return [find(i) for i in range(len(shapes))]
