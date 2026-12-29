from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from typing import Any, ClassVar

import numpy as np

from .boxes import EPS, Boxes, gap

Bounds = tuple[float, float, float, float]
MAX_DEPTH = 100
MAX_NODES = 1_000_000
LEAF_POINTS = 4096
LEAF_CHILDREN = 8
MANY_EDGES = 256
GROUP = 64


@dataclass(frozen=True)
class Tag:
    """What a piece of geometry is, so evaluation can answer whose copper this is."""

    net: str | None = None
    ref: str | None = None
    pin: str | None = None
    layer: str | None = None
    kind: str | None = None


@dataclass(frozen=True)
class Node:
    """A signed distance field: negative inside, positive outside, millimetres.

    Every node is 1-Lipschitz with the right sign, so `abs(value)` never overstates the
    distance to the boundary. `exact_outside` and `exact_inside` say where it equals it.
    Angles are degrees, turning +x towards +y.
    """

    tag: Tag | None = field(default=None, kw_only=True)
    kind: ClassVar[str] = ""

    def distance(self, x, y) -> np.ndarray:
        x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
        return self._sample(x.ravel(), y.ravel(), False)[0].reshape(x.shape)

    def gradient(self, x, y) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
        d, gx, gy = self._sample(x.ravel(), y.ravel(), True)
        return d.reshape(x.shape), gx.reshape(x.shape), gy.reshape(x.shape)

    def owner(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        """Distance and the index into `leaves` of the nearest leaf."""
        x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
        d, who = self._forest.nearest(x.ravel(), y.ravel())
        return d.reshape(x.shape), who.reshape(x.shape)

    @cached_property
    def leaves(self) -> tuple[Node, ...]:
        return tuple(_leaves(self, None))

    @cached_property
    def _forest(self) -> _Forest:
        return _Forest(self.leaves)

    def box(self) -> tuple[float, ...] | None:
        """Row for `Boxes` when this node is a single rounded box."""
        return None

    @property
    def exact_outside(self) -> bool:
        return True

    @property
    def exact_inside(self) -> bool:
        return True

    def bounds(self) -> Bounds:
        raise NotImplementedError

    def _sample(self, x, y, grad: bool):
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "tag":
                if value is not None:
                    out["tag"] = {k: v for k, v in vars(value).items() if v is not None}
            elif isinstance(value, Node):
                out[f.name] = value.to_dict()
            elif f.name == "children":
                out[f.name] = [c.to_dict() for c in value]
            elif f.name == "loops":
                out[f.name] = [[list(p) for p in loop] for loop in value]
            else:
                out[f.name] = value
        return out

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), allow_nan=False)


class _Primitive(Node):
    def _sample(self, x, y, grad):
        b = Boxes(*self.box())
        return b.gradient(x, y) if grad else (b.distance(x, y),)

    def bounds(self) -> Bounds:
        return tuple(float(v) for v in Boxes(*self.box()).bounds())


@dataclass(frozen=True)
class Circle(_Primitive):
    x: float
    y: float
    radius: float
    kind: ClassVar[str] = "circle"

    def __post_init__(self):
        _finite(self.x, self.y)
        _positive(self.radius)

    def box(self):
        return (self.x, self.y, 1.0, 0.0, 0.0, 0.0, self.radius)


@dataclass(frozen=True)
class Rect(_Primitive):
    """Centred rectangle with corner `radius`, rotated by `angle` about its centre."""

    x: float
    y: float
    width: float
    height: float
    angle: float = 0.0
    radius: float = 0.0
    kind: ClassVar[str] = "rect"

    def __post_init__(self):
        _finite(self.x, self.y, self.angle, self.radius)
        _positive(self.width, self.height)
        if not 0 <= self.radius <= min(self.width, self.height) / 2 + EPS:
            raise ValueError("corner radius must be between 0 and half the shorter side")

    def box(self):
        u, v = _unit(self.angle)
        r = self.radius
        a, b = max(self.width / 2 - r, 0.0), max(self.height / 2 - r, 0.0)
        return (self.x, self.y, u, v, a, b, r)


@dataclass(frozen=True)
class Capsule(_Primitive):
    """A track: every point within `width / 2` of the segment."""

    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    kind: ClassVar[str] = "capsule"

    def __post_init__(self):
        _finite(self.x1, self.y1, self.x2, self.y2)
        _positive(self.width)

    def box(self):
        dx, dy = self.x2 - self.x1, self.y2 - self.y1
        length = math.hypot(dx, dy)
        u, v = (dx / length, dy / length) if length > EPS else (1.0, 0.0)
        x, y = (self.x1 + self.x2) / 2, (self.y1 + self.y2) / 2
        return (x, y, u, v, length / 2, 0.0, self.width / 2)


@dataclass(frozen=True)
class Polygon(Node):
    """One or more closed loops filled by the even-odd rule, so inner loops are holes."""

    loops: tuple[tuple[tuple[float, float], ...], ...]
    kind: ClassVar[str] = "polygon"

    def __post_init__(self):
        loops = []
        for loop in self.loops:
            points = [(float(x), float(y)) for x, y in loop]
            for p in points:
                _finite(*p)
            if len(points) > 1 and points[0] == points[-1]:
                points.pop()
            if len(points) < 3:
                raise ValueError("a polygon loop needs at least three points")
            loops.append(tuple(points))
        if not loops:
            raise ValueError("a polygon needs at least one loop")
        object.__setattr__(self, "loops", tuple(loops))

    @cached_property
    def edges(self) -> np.ndarray:
        """Rows of x1, y1, x2, y2."""
        rows = [np.hstack([p, np.roll(p, -1, axis=0)]) for p in map(np.asarray, self.loops)]
        return np.concatenate(rows)

    @cached_property
    def edge_boxes(self) -> Boxes:
        x1, y1, x2, y2 = self.edges.T
        size = np.hypot(x2 - x1, y2 - y1)
        safe = np.where(size > 0, size, 1.0)
        u, v = np.where(size > 0, (x2 - x1) / safe, 1.0), (y2 - y1) / safe
        zero = np.zeros(len(size))
        return Boxes((x1 + x2) / 2, (y1 + y2) / 2, u, v, size / 2, zero, zero)

    @cached_property
    def _edge_forest(self) -> _Forest:
        return _Forest((), self.edge_boxes)

    def contains(self, x, y) -> np.ndarray:
        x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
        px, py = x.ravel(), y.ravel()
        order = np.argsort(py, kind="stable")
        px, py = px[order], py[order]
        x1, y1, x2, y2 = self.edges.T
        # Each edge meets only the points whose height it spans.
        low = np.searchsorted(py, np.minimum(y1, y2), side="left")
        count = np.searchsorted(py, np.maximum(y1, y2), side="left") - low
        total = np.cumsum(count)
        crossings = np.zeros(len(px), dtype=int)
        at = 0
        while at < len(count):
            base = total[at - 1] if at else 0
            stop = max(int(np.searchsorted(total, base + 4_000_000, side="right")), at + 1)
            n = count[at:stop]
            e = np.repeat(np.arange(at, stop), n)
            p = low[e] + np.arange(len(e)) - np.repeat(np.cumsum(n) - n, n)
            cut = x1[e] + (py[p] - y1[e]) * (x2[e] - x1[e]) / (y2[e] - y1[e])
            crossings += np.bincount(p[px[p] < cut], minlength=len(px))
            at = stop
        inside = np.empty(len(px), bool)
        inside[order] = crossings % 2 == 1
        return inside.reshape(x.shape)

    def bounds(self) -> Bounds:
        e = self.edges
        return (e[:, 0].min(), e[:, 1].min(), e[:, 0].max(), e[:, 1].max())

    def _nearest_edge(self, x, y) -> np.ndarray:
        if len(self.edges) > MANY_EDGES:
            return self._edge_forest.nearest(x, y)[1]
        x1, y1, x2, y2 = self.edges.T
        ex, ey = x2 - x1, y2 - y1
        wx, wy = x[:, None] - x1, y[:, None] - y1
        size = np.maximum(ex * ex + ey * ey, EPS * EPS)
        t = np.clip((wx * ex + wy * ey) / size, 0, 1)
        return np.argmin((wx - t * ex) ** 2 + (wy - t * ey) ** 2, axis=1)

    def _sample(self, x, y, grad):
        step = max(1, 1_000_000 // min(len(self.edges), MANY_EDGES))
        near = [
            self._nearest_edge(x[i : i + step], y[i : i + step])
            for i in range(0, max(len(x), 1), step)
        ]
        x1, y1, x2, y2 = self.edges[np.concatenate(near)].T
        ex, ey = x2 - x1, y2 - y1
        size = np.maximum(ex * ex + ey * ey, EPS * EPS)
        t = np.clip(((x - x1) * ex + (y - y1) * ey) / size, 0, 1)
        dx, dy = x - x1 - t * ex, y - y1 - t * ey
        d = np.sqrt(dx * dx + dy * dy)
        sign = np.where(self.contains(x, y), -1.0, 1.0)
        if not grad:
            return (sign * d,)
        length = np.sqrt(size)
        nx, ny = ey / length, -ex / length
        probe = 1e-7
        flip = np.where(self.contains(x + probe * nx, y + probe * ny), -1.0, 1.0)
        edge = d < 1e-9
        safe = np.where(edge, 1.0, d)
        gx = np.where(edge, nx * flip, sign * dx / safe)
        gy = np.where(edge, ny * flip, sign * dy / safe)
        return sign * d, gx, gy


@dataclass(frozen=True)
class Union(Node):
    """Exact outside; inside, a bound wherever children overlap."""

    children: tuple[Node, ...]
    kind: ClassVar[str] = "union"

    def __post_init__(self):
        object.__setattr__(self, "children", tuple(self.children))
        if not self.children:
            raise ValueError("a union needs at least one child")

    @property
    def exact_outside(self):
        return all(c.exact_outside for c in self.children)

    @property
    def exact_inside(self):
        return len(self.children) == 1 and self.children[0].exact_inside

    def bounds(self) -> Bounds:
        b = np.array([c.bounds() for c in self.children])
        return (*b[:, :2].min(axis=0).tolist(), *b[:, 2:].max(axis=0).tolist())

    def _sample(self, x, y, grad):
        d, who = self._forest.nearest(x, y)
        return self._forest.gradient(who, x, y) if grad else (d,)


@dataclass(frozen=True)
class Intersection(Node):
    """Exact inside; outside near a corner of the result, only a lower bound."""

    children: tuple[Node, ...]
    kind: ClassVar[str] = "intersection"

    def __post_init__(self):
        object.__setattr__(self, "children", tuple(self.children))
        if not self.children:
            raise ValueError("an intersection needs at least one child")

    @property
    def exact_outside(self):
        return len(self.children) == 1 and self.children[0].exact_outside

    @property
    def exact_inside(self):
        return all(c.exact_inside for c in self.children)

    def bounds(self) -> Bounds:
        b = np.array([c.bounds() for c in self.children])
        low, high = b[:, :2].max(axis=0), b[:, 2:].min(axis=0)
        return (*low.tolist(), *np.maximum(low, high).tolist())

    def _sample(self, x, y, grad):
        return _largest([c._sample(x, y, grad) for c in self.children])


@dataclass(frozen=True)
class Difference(Node):
    """`base` with `cut` removed. Exact inside when both are; outside, a lower bound."""

    base: Node
    cut: Node
    kind: ClassVar[str] = "difference"

    @property
    def exact_outside(self):
        return False

    @property
    def exact_inside(self):
        return self.base.exact_inside and self.cut.exact_outside

    def bounds(self) -> Bounds:
        return self.base.bounds()

    def _sample(self, x, y, grad):
        return _largest(
            [self.base._sample(x, y, grad), tuple(-t for t in self.cut._sample(x, y, grad))]
        )


@dataclass(frozen=True)
class Offset(Node):
    """Grow by `amount`, or shrink when negative. Exact only on the side it moves towards."""

    child: Node
    amount: float
    kind: ClassVar[str] = "offset"

    def __post_init__(self):
        _finite(self.amount)

    @property
    def exact_outside(self):
        return self.child.exact_outside and (self.amount >= 0 or self.box() is not None)

    @property
    def exact_inside(self):
        return self.child.exact_inside and (self.amount <= 0 or self.box() is not None)

    def box(self):
        row = self.child.box()
        if row is None or row[6] + self.amount < 0:
            return None
        return (*row[:6], row[6] + self.amount)

    def bounds(self) -> Bounds:
        grow = max(self.amount, 0.0)
        x0, y0, x1, y1 = self.child.bounds()
        return (x0 - grow, y0 - grow, x1 + grow, y1 + grow)

    def _sample(self, x, y, grad):
        d, *rest = self.child._sample(x, y, grad)
        return (d - self.amount, *rest)


class _Rigid(Node):
    @property
    def exact_outside(self):
        return self.child.exact_outside

    @property
    def exact_inside(self):
        return self.child.exact_inside

    def _matrix(self) -> tuple[float, float, float, float, float, float]:
        """Child to parent: x' = a x + b y + e, y' = c x + d y + f."""
        raise NotImplementedError

    def box(self):
        row = self.child.box()
        if row is None:
            return None
        a, b, c, d, e, f = self._matrix()
        x, y, u, v, *rest = row
        return (a * x + b * y + e, c * x + d * y + f, a * u + b * v, c * u + d * v, *rest)

    def bounds(self) -> Bounds:
        if row := self.box():
            return tuple(float(v) for v in Boxes(*row).bounds())
        x0, y0, x1, y1 = self.child.bounds()
        a, b, c, d, e, f = self._matrix()
        x, y = np.array([x0, x1, x1, x0]), np.array([y0, y0, y1, y1])
        px, py = a * x + b * y + e, c * x + d * y + f
        return (float(px.min()), float(py.min()), float(px.max()), float(py.max()))

    def _sample(self, x, y, grad):
        a, b, c, d, e, f = self._matrix()
        px, py = x - e, y - f
        out = self.child._sample(a * px + c * py, b * px + d * py, grad)
        if not grad:
            return out
        v, gx, gy = out
        return v, a * gx + b * gy, c * gx + d * gy


@dataclass(frozen=True)
class Translate(_Rigid):
    child: Node
    dx: float
    dy: float
    kind: ClassVar[str] = "translate"

    def __post_init__(self):
        _finite(self.dx, self.dy)

    def _matrix(self):
        return (1.0, 0.0, 0.0, 1.0, self.dx, self.dy)


@dataclass(frozen=True)
class Rotate(_Rigid):
    child: Node
    angle: float
    cx: float = 0.0
    cy: float = 0.0
    kind: ClassVar[str] = "rotate"

    def __post_init__(self):
        _finite(self.angle, self.cx, self.cy)

    def _matrix(self):
        c, s = _unit(self.angle)
        x, y = self.cx, self.cy
        return (c, -s, s, c, x - c * x + s * y, y - s * x - c * y)


@dataclass(frozen=True)
class Mirror(_Rigid):
    """Reflect across the line where coordinate `axis` equals `at`."""

    child: Node
    axis: str = "x"
    at: float = 0.0
    kind: ClassVar[str] = "mirror"

    def __post_init__(self):
        _finite(self.at)
        if self.axis not in ("x", "y"):
            raise ValueError("mirror axis must be 'x' or 'y'")

    def _matrix(self):
        if self.axis == "x":
            return (-1.0, 0.0, 0.0, 1.0, 2 * self.at, 0.0)
        return (1.0, 0.0, 0.0, -1.0, 0.0, 2 * self.at)


class _Forest:
    """A union flattened to leaves: boxes evaluated in bulk, anything else one by one."""

    def __init__(self, leaves: tuple[Node, ...], boxes: Boxes | None = None):
        self.leaves = leaves
        if boxes is None:
            rows = [leaf.box() for leaf in leaves]
            self.box_ids = np.array([i for i, r in enumerate(rows) if r], dtype=int)
            self.boxes = Boxes.of([r for r in rows if r])
            self.other = np.array([i for i, r in enumerate(rows) if not r], dtype=int)
        else:
            self.box_ids, self.boxes = np.arange(len(boxes)), boxes
            self.other = np.empty(0, int)

    @cached_property
    def _groups(self):
        """Circles around runs of neighbouring boxes, so a query need not visit every box."""
        order, box = np.arange(len(self.boxes)), self.boxes.bounds()
        span = max(np.ptp(box[:, 0]), np.ptp(box[:, 1]), EPS)
        cell = [((box[:, k] - box[:, k].min()) / span * 65535).astype(np.int64) for k in (0, 1)]
        key = sum(
            ((c >> bit) & 1) << (2 * bit + k) for bit in range(16) for k, c in enumerate(cell)
        )
        order = np.argsort(key, kind="stable")
        starts = np.arange(0, len(order), GROUP)
        low = np.minimum.reduceat(box[order, :2], starts, axis=0)
        high = np.maximum.reduceat(box[order, 2:], starts, axis=0)
        middle = (low + high) / 2
        return order, middle, np.hypot(*(high - low).T) / 2

    def _candidates(self, x, y) -> np.ndarray:
        """Boxes that can be nearest to some point of the tile."""
        if len(self.boxes) <= 4 * GROUP:
            return np.arange(len(self.boxes))
        order, middle, radius = self._groups
        x0, x1, y0, y1 = x.min(), x.max(), y.min(), y.max()
        half = math.hypot(x1 - x0, y1 - y0) / 2
        away = np.hypot(middle[:, 0] - (x0 + x1) / 2, middle[:, 1] - (y0 + y1) / 2)
        keep = np.nonzero(away - radius <= (away + radius).min() + 2 * half + 1e-9)[0]
        slots = (keep[:, None] * GROUP + np.arange(GROUP)).ravel()
        return np.sort(order[slots[slots < len(order)]])

    def _all(self, ids, other, x, y) -> np.ndarray:
        rows = [self.boxes[ids[:, None]].distance(x, y)] if len(ids) else []
        rows += [self.leaves[i]._sample(x, y, False)[0][None] for i in other]
        return np.concatenate(rows)

    def nearest(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        d = np.full(len(x), np.inf)
        who = np.full(len(x), -1)
        if not len(x):
            return d, who
        stack = [(np.arange(len(x)), self._candidates(x, y), self.other)]
        while stack:
            pts, ids, other = stack.pop()
            px, py = x[pts], y[pts]
            count = len(ids) + len(other)
            if count > 1:
                x0, x1, y0, y1 = px.min(), px.max(), py.min(), py.max()
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                half = math.hypot(x1 - x0, y1 - y0) / 2
                # Leaves are 1-Lipschitz, so the centre value bounds them over the whole tile.
                mid = self._all(ids, other, np.array([cx]), np.array([cy]))[:, 0]
                keep = mid - half <= mid.min() + half + 1e-9
                ids, other = ids[keep[: len(ids)]], other[keep[len(ids) :]]
                count = len(ids) + len(other)
                big = len(pts) * count > LEAF_POINTS * LEAF_CHILDREN
                if big and count > 1 and len(pts) > 16 and half > 0:
                    if x1 - x0 >= y1 - y0:
                        low = px <= cx
                    else:
                        low = py <= cy
                    if low.any() and not low.all():
                        stack.append((pts[low], ids, other))
                        stack.append((pts[~low], ids, other))
                        continue
            step = max(1, 2_000_000 // count)
            names = np.concatenate([self.box_ids[ids], other])
            for i in range(0, len(pts), step):
                part = pts[i : i + step]
                values = self._all(ids, other, x[part], y[part])
                best = np.argmin(values, axis=0)
                d[part] = values[best, np.arange(len(part))]
                who[part] = names[best]
        return d, who

    def gradient(self, who, x, y):
        out = np.empty((3, len(x)))
        slot = np.full(len(self.leaves), -1)
        slot[self.box_ids] = np.arange(len(self.box_ids))
        at = slot[who]
        simple = at >= 0
        if simple.any():
            out[:, simple] = self.boxes[at[simple]].gradient(x[simple], y[simple])
        for i in np.unique(who[~simple]):
            m = who == i
            out[:, m] = self.leaves[i]._sample(x[m], y[m], True)
        return tuple(out)


def _leaves(node: Node, tag: Tag | None):
    tag = node.tag or tag
    if isinstance(node, Union):
        for child in node.children:
            yield from _leaves(child, tag)
        return
    # Rigid moves and offsets distribute over a union, so push them down to its leaves.
    if isinstance(node, _Rigid | Offset) and node.box() is None:
        inner = list(_leaves(node.child, tag))
        if len(inner) > 1 or inner[0] is not node.child:
            for leaf in inner:
                yield from _leaves(replace(node, child=leaf, tag=leaf.tag), leaf.tag)
            return
        if isinstance(node, _Rigid) and isinstance(inner[0], Polygon):
            a, b, c, d, e, f = node._matrix()
            yield Polygon(
                tuple(
                    tuple((a * x + b * y + e, c * x + d * y + f) for x, y in loop)
                    for loop in inner[0].loops
                ),
                tag=inner[0].tag,
            )
            return
    yield node if node.tag == tag else replace(node, tag=tag)


def _largest(parts):
    values = np.stack([p[0] for p in parts])
    best = np.argmax(values, axis=0)
    col = np.arange(values.shape[1])
    return tuple(np.stack(t)[best, col] for t in zip(*parts, strict=True))


def _unit(angle: float) -> tuple[float, float]:
    quarter = angle / 90
    if quarter == int(quarter):
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[int(quarter) % 4]
    return math.cos(math.radians(angle)), math.sin(math.radians(angle))


def _finite(*values: float) -> None:
    for v in values:
        if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
            raise ValueError(f"expected a finite number, got {v!r}")


def _positive(*values: float) -> None:
    _finite(*values)
    if min(values) <= 0:
        raise ValueError("sizes must be greater than zero")


def pose_gradient(node: Node, x, y, dx: float, dy: float, angle: float):
    """Field of `node` rotated by `angle` about its origin then moved by `(dx, dy)`.

    Returns the value and its derivatives by dx, dy (per mm) and angle (per radian).
    """
    x, y = np.asarray(x, float), np.asarray(y, float)
    d, gx, gy = Translate(Rotate(node, angle), dx, dy).gradient(x, y)
    return d, -gx, -gy, gx * (y - dy) - gy * (x - dx)


KINDS: dict[str, type[Node]] = {
    c.kind: c
    for c in (
        Circle, Rect, Capsule, Polygon, Union, Intersection, Difference, Offset, Translate,
        Rotate, Mirror,
    )
}  # fmt: skip


def from_dict(data: Any) -> Node:
    """Build a tree from plain data. Only the kinds above exist; nothing is executed."""
    budget = [MAX_NODES]

    def build(item: Any, depth: int) -> Node:
        budget[0] -= 1
        if depth > MAX_DEPTH or budget[0] < 0:
            raise ValueError("tree is too deep or too large")
        kind = item.get("kind") if isinstance(item, dict) else None
        cls = KINDS.get(kind) if isinstance(kind, str) else None
        if cls is None:
            raise ValueError(f"unknown node kind {kind!r}")
        names = {f.name for f in fields(cls)}
        if extra := set(item) - names - {"kind"}:
            raise ValueError(f"unknown fields for {kind}: {sorted(extra)}")
        args = {k: v for k, v in item.items() if k != "kind"}
        for key in ("child", "base", "cut"):
            if key in args:
                args[key] = build(args[key], depth + 1)
        if "children" in args:
            if not isinstance(args["children"], list):
                raise ValueError("children must be a list")
            args["children"] = tuple(build(c, depth + 1) for c in args["children"])
        if args.get("tag") is not None:
            args["tag"] = _tag(args["tag"])
        try:
            return cls(**args)
        except TypeError as e:
            raise ValueError(f"bad {kind} node: {e}") from None

    return build(data, 0)


def _tag(data: Any) -> Tag:
    names = {f.name for f in fields(Tag)}
    if not isinstance(data, dict) or set(data) - names:
        raise ValueError("bad tag")
    if not all(v is None or isinstance(v, str) for v in data.values()):
        raise ValueError("tag values must be text")
    return Tag(**data)


def from_json(text: str) -> Node:
    try:
        return from_dict(json.loads(text))
    except RecursionError:
        raise ValueError("tree is too deep or too large") from None


@dataclass(frozen=True)
class Meeting:
    """Where two fields come closest. `value` is negative when they overlap."""

    value: float
    x: float
    y: float
    exact: bool


def meet(one: Node, two: Node) -> Meeting:
    """The smallest `a + b`, which is the gap between two disjoint shapes.

    Boxes and polygons are solved exactly. Other trees are searched numerically and can miss a
    feature smaller than 1/64 of the pair's extent, so `exact` is false for them.
    """
    best = None
    for a in one.leaves:
        for b in two.leaves:
            m = _meet_leaves(a, b)
            if best is None or m.value < best.value:
                best = m
    return best


def _pieces(node: Node) -> tuple[Boxes, Polygon | None] | None:
    if row := node.box():
        return Boxes.of([row]), None
    if isinstance(node, Polygon):
        return node.edge_boxes, node
    return None


def _meet_leaves(a: Node, b: Node) -> Meeting:
    pa, pb = _pieces(a), _pieces(b)
    if pa is None or pb is None:
        return _search(a, b)
    (ba, polya), (bb, polyb) = pa, pb
    i, j = (t.ravel() for t in np.indices((len(ba), len(bb))))
    g = gap(ba[i], bb[j])
    k = int(np.argmin(g.value))
    value, x, y = float(g.value[k]), float(g.x[k]), float(g.y[k])
    for poly, other, node in ((polya, bb, b), (polyb, ba, a)):
        if poly is None:
            continue
        inside = poly.contains(other.x, other.y)
        if inside.any():
            px, py = other.x[inside], other.y[inside]
            total = a.distance(px, py) + b.distance(px, py)
            m = int(np.argmin(total))
            if total[m] < value:
                value, x, y = float(total[m]), float(px[m]), float(py[m])
    return Meeting(value, x, y, True)


def _search(a: Node, b: Node, grid: int = 64, steps: int = 60) -> Meeting:
    box = np.array([a.bounds(), b.bounds()])
    x0, y0 = box[:, :2].min(axis=0)
    x1, y1 = box[:, 2:].max(axis=0)
    gx, gy = np.meshgrid(np.linspace(x0, x1, grid), np.linspace(y0, y1, grid))
    x, y = gx.ravel(), gy.ravel()
    total = a.distance(x, y) + b.distance(x, y)
    start = np.argsort(total, kind="stable")[:: max(1, grid // 16)][:64]
    x, y = x[start], y[start]
    best = total[start]
    bx, by = x.copy(), y.copy()
    for _ in range(steps):
        da, ax, ay = a.gradient(x, y)
        db, cx, cy = b.gradient(x, y)
        better = da + db < best
        best = np.where(better, da + db, best)
        bx, by = np.where(better, x, bx), np.where(better, y, by)
        # Averaging the two projections walks to the closest pair of boundary points.
        x = x - (da * ax + db * cx) / 2
        y = y - (da * ay + db * cy) / 2
    k = int(np.argmin(best))
    return Meeting(float(best[k]), float(bx[k]), float(by[k]), False)
