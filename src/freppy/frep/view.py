from __future__ import annotations

import base64
import itertools
import math
import re
import struct
import zlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np

from freppy.models import FieldLine, FieldMap, FieldProgram, PartField

from .board import BoardField
from .boxes import Boxes
from .grid import contours
from .nodes import Bounds, Capsule, Circle, Node, Polygon, Rect, Tag, Union

MARGIN = 1.0
MIN_PX, MAX_PX = 16, 1600
RANGE = 32767
FIRST_TILE, TILE = 128, 8
CHUNK = 8000
MAX_POINTS = 6
OUTSIDE, BOARD, COPPER, FAR, HOLE = (
    (255, 255, 255), (0, 0, 0), (125, 90, 60), (62, 45, 30), (40, 70, 225)
)  # fmt: skip


def field_map(
    field: BoardField, layer: str, px: int = 900, min_gap: float | None = None
) -> FieldMap:
    """Row r, column c is the point (x + c * step, y + r * step)."""
    if layer not in field.layers:
        raise ValueError(f"this board has no copper layer {layer!r}")
    if not MIN_PX <= px <= MAX_PX:
        raise ValueError(f"px must be between {MIN_PX} and {MAX_PX}")
    x0, y0, x1, y1 = map(float, field.outline.bounds() if field.outline else field.bounds())
    wide, high = x1 - x0 + 2 * MARGIN, y1 - y0 + 2 * MARGIN
    # A long narrow board would otherwise ask for millions of rows.
    step = max(wide / px, high / (2 * px))
    grid = _Grid(
        x0 - MARGIN + step / 2,
        y0 - MARGIN + step / 2,
        step,
        max(1, round(wide / step)),
        max(1, math.ceil(high / step - 1e-9)),
    )
    copper = field.layer(layer)
    leaves = copper.leaves if copper else ()
    nets = sorted({leaf.tag.net for leaf in leaves}, key=lambda n: (n is not None, n)) or [None]
    index = {net: i for i, net in enumerate(nets)}
    distance, nearest, other = _sample(grid, leaves, [index[leaf.tag.net] for leaf in leaves])
    edge = _sample(grid, (field.outline,), [0])[0] if field.outline else None
    return FieldMap(
        layer=layer,
        layers=list(field.layers),
        x=grid.x,
        y=grid.y,
        step=step,
        width=grid.width,
        height=grid.height,
        nets=nets,
        distance=_microns(distance),
        nearest=_text(nearest.astype("<u2")),
        other=_microns(other),
        outline=None if edge is None else _microns(edge),
        min_gap=min_gap,
    )


def picture(
    field: BoardField,
    px: int = 900,
    box: Bounds | None = None,
    layers: list[str] | None = None,
    fills: bool = False,
) -> tuple[bytes, Bounds]:
    """A PNG of the board, and the box in millimetres that it covers.

    The first of `layers` is the near side. Without `layers` both outer sides are shown.
    """
    if not MIN_PX <= px <= MAX_PX:
        raise ValueError(f"px must be between {MIN_PX} and {MAX_PX}")
    if layers is None:
        layers = list(dict.fromkeys([*field.layers[:1], *field.layers[-1:]]))
    for layer in layers:
        if layer not in field.layers:
            raise ValueError(f"this board has no copper layer {layer!r}")
    if box is None:
        x0, y0, x1, y1 = map(float, field.outline.bounds() if field.outline else field.bounds())
        margin = max((x1 - x0) * 0.045, 0.5)
        box = x0 - margin, y0 - margin, x1 + margin, y1 + margin
    x0, y0, x1, y1 = box
    if not all(map(math.isfinite, box)) or max(map(abs, box)) > 1e5:
        raise ValueError("box must hold four lengths in millimetres")
    if x1 - x0 < 1e-3 or y1 - y0 < 1e-3:
        raise ValueError("box must be x0,y0,x1,y1 with x0 < x1 and y0 < y1")
    step = max((x1 - x0) / px, (y1 - y0) / (2 * px))
    grid = _Grid(
        x0 + step / 2,
        y0 + step / 2,
        step,
        max(1, round((x1 - x0) / step)),
        max(1, round((y1 - y0) / step)),
    )
    image = np.empty((grid.height, grid.width, 4), np.uint8)
    image[:] = (*(OUTSIDE if field.outline else BOARD), 255)
    whole = image.view(np.uint32)[..., 0]

    def paint(shapes: Iterable[Node], colour) -> None:
        shapes = [leaf for shape in shapes for leaf in shape.leaves]
        distance = _sample(grid, shapes, [0] * len(shapes), band=step)[0]
        solid = np.frombuffer(bytes((*colour, 255)), np.uint32)[0]
        np.copyto(whole, solid, where=distance <= -step / 2)
        edge = np.flatnonzero(np.abs(distance) < step / 2)
        part = (0.5 - distance.ravel()[edge] / step)[:, None]
        pixels = image.reshape(-1, 4)
        mixed = pixels[edge, :3] * (1 - part) + np.array(colour, np.float32) * part
        pixels[edge, :3] = np.rint(mixed)

    if field.outline:
        paint([field.outline], BOARD)
    for layer in reversed(layers):
        shown = [c.node for c in field.copper if layer in c.layers and (fills or c.kind != "zone")]
        paint(shown, COPPER if layer == layers[0] else FAR)
    paint([hole.node for hole in field.drills], HOLE)
    covered = x0, y0, x0 + grid.width * step, y0 + grid.height * step
    return _png(image[..., :3]), covered


def _png(image: np.ndarray) -> bytes:
    high, wide, _ = image.shape

    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = np.zeros((high, 1 + 3 * wide), np.uint8)
    rows[:, 1:] = image.reshape(high, -1)
    header = struct.pack(">IIBBBBB", wide, high, 8, 2, 0, 0, 0)
    return b"".join(
        [
            b"\x89PNG\r\n\x1a\n",
            chunk(b"IHDR", header),
            chunk(b"IDAT", zlib.compress(rows.tobytes(), 1)),
            chunk(b"IEND", b""),
        ]
    )


def program(field: BoardField) -> FieldProgram:
    """Every shape of the board as one line of text, in board coordinates."""
    holes = defaultdict(list)
    drilled = {}
    for hole in field.drills:
        if hole.ref is None and isinstance(hole.node, Circle):
            drilled[hole.node.x, hole.node.y] = hole.node
        else:
            holes[hole.ref].append(hole)
    parts, groups = defaultdict(list), defaultdict(list)
    for item in field.copper:
        (groups[item.kind] if item.ref is None else parts[item.ref]).append(item)

    def line(name: str, shape: str, item, layers=()) -> FieldLine:
        words = [name, shape, item.net or ""]
        ref, pin = getattr(item, "ref", None), getattr(item, "pin", None)
        text = "  ".join(" ".join(word.split()) for word in words if word)
        return FieldLine(text=text, layers=list(layers), ref=ref, pin=pin, net=item.net)

    lines = []
    if field.outline:
        lines.append(FieldLine(text=f"board  {_formula(field.outline)}"))
    for ref in sorted({*parts, *holes}, key=lambda name: (name is None, _natural(name or ""))):
        for item in sorted(parts[ref], key=lambda c: _natural(c.pin or "")):
            name = f"{ref}.{item.pin}" if item.pin else str(ref)
            lines += [line(name, _formula(leaf), item, item.layers) for leaf in item.node.leaves]
        for hole in sorted(holes[ref], key=lambda h: _natural(h.pin or "")):
            name = f"{ref or ''}.{hole.pin}" if hole.pin else ref or ""
            lines.append(line(name, f"hole {_formula(hole.node)}", hole))
    for kind in ("pad", "drawing", "track", "via", "zone"):
        for item in sorted(groups[kind], key=lambda c: (c.net or "", c.layers)):
            shape = _formula(item.node)
            hole = drilled.get((item.node.x, item.node.y)) if kind == "via" else None
            if hole:
                shape += f" hole {_call('circle', hole.radius)}"
            lines.append(line(kind, shape, item, item.layers))
    for zone in field.zones:
        if not zone.filled:
            lines.append(line("zone without fill", _formula(zone.node), zone, zone.layers))
    return FieldProgram(lines=lines)


def _natural(name: str) -> list[tuple[bool, int, str]]:
    return [
        (not word.isdecimal(), int(word) if word.isdecimal() else 0, word)
        for word in re.split(r"(\d+)", name)
        if word
    ]


def part_field(field: BoardField, ref: str, footprint: str | None = None) -> PartField:
    """The copper of one part in board coordinates, holes left out."""
    found = [c for c in field.copper if c.ref == ref]
    if not found:
        raise ValueError(f"{ref} has no copper on this board")
    layers, net = {}, {}
    for item in found:
        key = item.pin, item.node
        layers[key] = layers.get(key, ()) + item.layers
        net[key] = item.net
    mixed = len(set(layers.values())) > 1
    lines, nodes, by_layer = [], [], {}
    for (pin, node), names in layers.items():
        note = " ".join(f"{pin or ''} {'/'.join(names) if mixed else ''}".split())
        for leaf in node.leaves:
            lines.append((_formula(leaf), f"  # {note}" if note else ""))
            nodes.append(replace(leaf, tag=Tag(net[pin, node], ref, pin)))
            for name in names:
                by_layer.setdefault(name, []).append(leaf)
    if len(lines) == 1:
        text = "".join(lines[0])
    else:
        last = len(lines) - 1
        rows = [f"  {s}{',' if i < last else ''}{note}" for i, (s, note) in enumerate(lines)]
        text = "\n".join(["union(", *rows, ")"])
    return PartField(
        ref=ref,
        footprint=footprint,
        text=text,
        tree=(nodes[0] if len(nodes) == 1 else Union(tuple(nodes))).to_dict(),
        loops={name: _zero_lines(by_layer[name]) for name in field.layers if name in by_layer},
    )


def _short(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _call(name: str, *values: float) -> str:
    return f"{name}({', '.join(map(_short, values))})"


def _formula(node: Node) -> str:
    if isinstance(node, Circle):
        return f"{_call('circle', node.radius)} at {_call('', node.x, node.y)}"
    if isinstance(node, Capsule):
        ends = _call("", node.x1, node.y1), _call("", node.x2, node.y2)
        return f"capsule({ends[0]}, {ends[1]}, {_short(node.width)})"
    if isinstance(node, Polygon):
        points = [p for loop in node.loops for p in loop]
        if len(node.loops) == 1 and len(points) <= MAX_POINTS:
            return f"polygon({', '.join(_call('', *p) for p in points)})"
        x0, y0, x1, y1 = node.bounds()
        return f"polygon({len(points)} points) around {_call('', (x0 + x1) / 2, (y0 + y1) / 2)}"
    if not isinstance(node, Rect):
        if (row := node.box()) is None:
            return node.kind
        x, y, u, v, a, b, r = row
        node = Rect(x, y, 2 * (a + r), 2 * (b + r), math.degrees(math.atan2(v, u)), r)
    # A rectangle looks the same after half a turn, so the shorter angle is enough.
    angle = -((-node.angle + 90) % 180 - 90)
    short = min(node.width, node.height)
    if node.radius >= short / 2 - 1e-9:
        if abs(node.width - node.height) < 1e-9:
            return f"{_call('circle', short / 2)} at {_call('', node.x, node.y)}"
        shape = _call("pill", node.width, node.height)
    elif node.radius > 0:
        shape = f"{_call('rect', node.width, node.height)[:-1]}, corner {_short(node.radius)})"
    else:
        shape = _call("rect", node.width, node.height)
    turned = "" if _short(angle) == "0" else f" rotated {_short(angle)}"
    return f"{shape} at {_call('', node.x, node.y)}{turned}"


def _zero_lines(leaves: list[Node]) -> list[list[tuple[float, float]]]:
    """Exact outlines, except where shapes touch: there the union is traced."""
    leaves = list(dict.fromkeys(leaves))
    boxes = [leaf.bounds() for leaf in leaves]
    group = list(range(len(leaves)))
    for i, j in itertools.combinations(range(len(leaves)), 2):
        a, b = boxes[i], boxes[j]
        if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
            old, new = group[j], group[i]
            group = [new if g == old else g for g in group]
    loops = []
    for g in dict.fromkeys(group):
        members = [leaf for leaf, k in zip(leaves, group, strict=True) if k == g]
        if len(members) == 1 and (exact := _outline(members[0])):
            loops += exact
            continue
        shape = Union(tuple(members))
        x0, y0, x1, y1 = shape.bounds()
        step = min(max(max(x1 - x0, y1 - y0) / 400, 0.005), 0.1)
        loops += [loop.tolist() for loop in contours(shape, step)]
    return [[(round(float(x), 4), round(float(y), 4)) for x, y in loop] for loop in loops]


def _outline(node: Node):
    if isinstance(node, Polygon):
        return node.loops
    if (row := node.box()) is None:
        return None
    x, y, u, v, a, b, r = row
    turns = np.radians(np.linspace(0, 90, 9 if r > 0 else 1))
    points = []
    for k, (p, q) in enumerate(((a, b), (-a, b), (-a, -b), (a, -b))):
        angle = turns + k * math.pi / 2
        lx, ly = p + r * np.cos(angle), q + r * np.sin(angle)
        points += zip(x + u * lx - v * ly, y + v * lx + u * ly, strict=True)
    return [points]


def _text(values: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(values).tobytes()).decode()


def _microns(distance: np.ndarray) -> str:
    return _text(np.clip(np.rint(distance * 1000), -RANGE, RANGE).astype("<i2"))


@dataclass(frozen=True)
class _Grid:
    x: float
    y: float
    step: float
    width: int
    height: int


def _open_edges(polygon: Polygon) -> np.ndarray:
    """Edges that bound the even-odd area. What an even number of edges cover, such as the
    two sides of a slit, bounds nothing."""
    edges = np.rint(polygon.edges * 1e6).astype(np.int64)
    edges = edges[(edges[:, :2] != edges[:, 2:]).any(axis=1)]
    swap = (edges[:, 0] > edges[:, 2]) | ((edges[:, 0] == edges[:, 2]) & (edges[:, 1] > edges[:, 3]))
    edges[swap] = edges[swap][:, [2, 3, 0, 1]]
    edges, count = np.unique(edges, axis=0, return_counts=True)
    edges = edges[count % 2 == 1]
    level, upright = edges[:, 1] == edges[:, 3], edges[:, 0] == edges[:, 2]
    rows = [edges[~level & ~upright]]
    for mask, order in ((level, (1, 0, 2)), (upright, (0, 1, 3))):
        line, low, high = edges[mask][:, order].T
        rows.append(_odd_spans(line, low, high)[:, (1, 0, 2, 0) if order[0] else (0, 1, 0, 2)])
    return np.concatenate(rows) / 1e6


def _odd_spans(line, low, high) -> np.ndarray:
    """Rows of line, from, to where an odd number of spans on the same line lie."""
    ends = np.concatenate([np.stack([line, low], 1), np.stack([line, high], 1)])
    if not len(ends):
        return np.empty((0, 3), np.int64)
    ends, count = np.unique(ends, axis=0, return_counts=True)
    ends = ends[count % 2 == 1]
    return np.column_stack([ends[::2], ends[1::2, 1]])


class _Inside:
    """Which grid points lie inside each polygon, by counting edges to the left in every row."""

    def __init__(self, grid: _Grid, polygons: list[np.ndarray]):
        self.grid = grid
        count = len(polygons)
        self.top, self.left, self.high, self.wide = np.zeros((4, count), int)
        for i, e in enumerate(polygons):
            if not len(e):
                continue
            x, y = e[:, [0, 2]], e[:, [1, 3]]
            left = max(math.floor((x.min() - grid.x) / grid.step), 0)
            right = math.ceil((x.max() - grid.x) / grid.step) + 1
            top = max(math.floor((y.min() - grid.y) / grid.step), 0)
            bottom = math.ceil((y.max() - grid.y) / grid.step) + 1
            self.top[i], self.left[i] = top, left
            self.high[i] = max(min(bottom, _padded(grid.height)) - top, 0)
            self.wide[i] = max(min(right, _padded(grid.width)) - left, 0) + 1
        size = self.high * self.wide
        self.start = np.cumsum(size) - size
        owner = np.repeat(np.arange(count), [len(e) for e in polygons])
        x1, y1, x2, y2 = (np.concatenate(polygons) if polygons else np.empty((0, 4))).T
        low = np.ceil((np.minimum(y1, y2) - grid.y) / grid.step).astype(int) - self.top[owner]
        stop = np.ceil((np.maximum(y1, y2) - grid.y) / grid.step).astype(int) - self.top[owner]
        low, stop = np.maximum(low, 0), np.minimum(stop, self.high[owner])
        rows = np.maximum(stop - low, 0)
        e = np.repeat(np.arange(len(rows)), rows)
        row = low[e] + np.arange(len(e)) - np.repeat(np.cumsum(rows) - rows, rows)
        y = grid.y + (row + self.top[owner[e]]) * grid.step
        cut = x1[e] + (y - y1[e]) * (x2[e] - x1[e]) / (y2[e] - y1[e])
        column = np.ceil((cut - grid.x) / grid.step).astype(int) - self.left[owner[e]]
        column = np.clip(column, 0, self.wide[owner[e]] - 1)
        at = self.start[owner[e]] + row * self.wide[owner[e]] + column
        crossings = np.bincount(at, minlength=int(size.sum())).astype(np.uint8)
        # A row crosses a closed loop an even number of times, so the count need not restart.
        odd = np.add.accumulate(crossings, dtype=np.uint8) & 1
        self.flags = np.append(odd.astype(bool), False)

    def at(self, polygon, row, column) -> np.ndarray:
        r, c = row - self.top[polygon], column - self.left[polygon]
        wide = self.wide[polygon]
        hit = (r >= 0) & (r < self.high[polygon]) & (c >= 0) & (c < wide)
        return self.flags[np.where(hit, self.start[polygon] + r * wide + c, -1)]


def _padded(n: int) -> int:
    return -(-n // FIRST_TILE) * FIRST_TILE


def _starts(*keys: np.ndarray) -> np.ndarray:
    new = np.zeros(len(keys[0]), bool)
    new[:1] = True
    for key in keys:
        new[1:] |= key[1:] != key[:-1]
    return np.flatnonzero(new)


def _sample(
    grid: _Grid, leaves: Iterable[Node], nets: list[int], band: float | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Distance to the nearest leaf, its net, and the distance to the nearest leaf of another net.

    Fields change by at most one millimetre per millimetre, so the value in the middle of a tile
    tells which shapes can matter in it. Tiles are halved until few shapes are left in each.
    With `band`, points farther than that from every border only get the right sign.
    """
    shape = grid.height, grid.width
    rows, leaf_net, leaf_polygon, polygons = [], [], [], []
    for net, leaf in sorted(zip(nets, leaves, strict=True), key=lambda pair: pair[0]):
        if row := leaf.box():
            rows.append(np.array([row], float))
            leaf_polygon.append(-1)
        else:
            if not isinstance(leaf, Polygon):
                leaf = Polygon(tuple(tuple(map(tuple, c)) for c in contours(leaf, 0.02)))
            edges = _open_edges(leaf)
            if not len(edges):
                continue
            rows.append(_segments(edges))
            leaf_polygon.append(len(polygons))
            polygons.append(edges)
        leaf_net.append(net)
    if not rows:
        return np.full(shape, np.inf), np.zeros(shape, int), np.full(shape, np.inf)
    owner = np.repeat(np.arange(len(rows)), [len(r) for r in rows])
    table = np.concatenate(rows) - [grid.x, grid.y, 0, 0, 0, 0, 0]
    boxes, rough = Boxes(*table.T), table.astype(np.float32)
    net_of, polygon_of = np.array(leaf_net), np.array(leaf_polygon)
    inside = _Inside(grid, polygons)

    down, across = -(-grid.height // TILE), -(-grid.width // TILE)
    out = [np.empty((down, TILE, across, TILE), kind) for kind in (np.float32, int, np.float32)]
    for target, value in zip(out, (np.inf, 0, np.inf), strict=True):
        target.fill(value)

    size = FIRST_TILE
    down, across = _padded(grid.height) // size, _padded(grid.width) // size
    top, left = (t.ravel() * size for t in np.indices((down, across)))
    tile = np.repeat(np.arange(len(top)), len(owner))
    item = np.tile(np.arange(len(owner)), len(top))
    while True:
        keep, full = _useful(
            grid, size, top, left, tile, item, rough, owner, net_of, polygon_of, inside, band
        )
        tile, item = tile[keep], item[keep]
        for t in full:
            r, c, n = top[t] // TILE, left[t] // TILE, size // TILE
            out[0][r : r + n, :, c : c + n] = -np.inf
        if size == TILE or not len(tile):
            break
        size //= 2
        first = _starts(tile)
        top, left = top[tile[first]], left[tile[first]]
        count = np.diff(np.append(first, len(tile)))
        top = (top[:, None] + np.array([0, 0, size, size])).ravel()
        left = (left[:, None] + np.array([0, size, 0, size])).ravel()
        used = np.flatnonzero((top < grid.height) & (left < grid.width))
        top, left, parent = top[used], left[used], used // 4
        # Every quarter gets a copy of its parent's shapes.
        count = count[parent]
        end = np.cumsum(count)
        tile = np.repeat(np.arange(len(used)), count)
        item = item[np.repeat(first[parent] - end + count, count) + np.arange(end[-1])]

    first = np.append(_starts(tile), len(tile))
    cuts = np.unique(np.searchsorted(first, np.arange(0, len(tile) + CHUNK, CHUNK)))
    cuts = np.unique(np.minimum(cuts, len(first) - 1)).tolist()
    for begin, end in itertools.pairwise(cuts):
        some = slice(first[begin], first[end])
        values = _tiles(
            grid, top, left, tile[some], item[some], boxes, owner, net_of, polygon_of, inside
        )
        at = tile[first[begin:end]]
        for target, value in zip(out, values, strict=True):
            target[top[at] // TILE, :, left[at] // TILE, :] = value.transpose(2, 0, 1)
    return tuple(
        o.reshape(o.shape[0] * TILE, -1)[: grid.height, : grid.width] for o in out
    )


def _segments(edges: np.ndarray) -> np.ndarray:
    x1, y1, x2, y2 = edges.T
    size = np.hypot(x2 - x1, y2 - y1)
    zero = np.zeros(len(edges))
    middle = (x1 + x2) / 2, (y1 + y2) / 2
    return np.stack([*middle, (x2 - x1) / size, (y2 - y1) / size, size / 2, zero, zero], axis=1)


def _useful(grid, size, top, left, tile, item, rough, owner, net_of, polygon_of, inside, band):
    """Pairs in which the shape can set a value somewhere in the tile, and tiles all inside."""
    row, column = top + size // 2, left + size // 2
    # The last term covers the rounding of single precision.
    reach = 2 * math.hypot(size / 2, size / 2) * grid.step + 1e-3
    x, y, u, v, a, b, r = rough.take(item, axis=0).T
    dx = (column * grid.step).astype(np.float32)[tile] - x
    dy = (row * grid.step).astype(np.float32)[tile] - y
    qx, qy = np.abs(dx * u + dy * v) - a, np.abs(dy * u - dx * v) - b
    mx, my = np.maximum(qx, 0), np.maximum(qy, 0)
    value = np.sqrt(mx * mx + my * my) + np.minimum(np.maximum(qx, qy), 0) - r
    leaf = owner[item]
    first = _starts(tile, leaf)
    length = np.diff(np.append(first, len(tile)))
    t, l_ = tile[first], leaf[first]
    best = np.minimum.reduceat(value, first)
    near = value <= np.repeat(best, length) + reach
    p = polygon_of[l_]
    poly = p >= 0
    best[poly] *= np.where(inside.at(p[poly], row[t[poly]], column[t[poly]]), -1, 1)

    n = net_of[l_]
    first_net = _starts(t, n)
    per_net = np.minimum.reduceat(best, first_net)
    per_leaf = np.repeat(per_net, np.diff(np.append(first_net, len(t))))
    net_tile = t[first_net]
    first_tile = _starts(net_tile)
    lengths = np.diff(np.append(first_tile, len(net_tile)))
    lowest = np.repeat(np.minimum.reduceat(per_net, first_tile), lengths)
    winner = np.flatnonzero(per_net == lowest)
    rest = per_net.copy()
    rest[winner[_starts(net_tile[winner])]] = np.inf
    second = np.minimum.reduceat(rest, first_tile)
    limit = np.minimum(per_leaf, second[t]) + reach
    wanted, full = best <= limit, np.empty(0, int)
    if band is not None:
        lowest = np.minimum.reduceat(per_net, first_tile)
        full = net_tile[first_tile][lowest < -reach / 2 - band]
        covered = np.zeros(len(top), bool)
        covered[full] = True
        wanted &= (best <= reach / 2 + band) & ~covered[t]
    return near & np.repeat(wanted, length), full


def _tiles(grid, top, left, tile, item, boxes, owner, net_of, polygon_of, inside):
    """Values per row and column of the tile, tiles last so that numpy works along them."""
    steps = np.arange(TILE)[:, None]
    # Relative to its tile, single precision is far finer than a micrometre.
    x = boxes.x[item] - left[tile] * grid.step
    y = boxes.y[item] - top[tile] * grid.step
    dx, dy = ((steps * grid.step - at).astype(np.float32) for at in (x, y))
    u, v, a, b, r = (getattr(boxes, k)[item].astype(np.float32) for k in "uvabr")
    qx = (dx * u)[None] + (dy * v)[:, None]
    qy = (dy * u)[:, None] - (dx * v)[None]
    for q, half in ((qx, a), (qy, b)):
        np.abs(q, out=q)
        q -= half
    # Only a shape with two sides has an inside; along a line the second term is never negative.
    solid = np.flatnonzero(b > 0)
    within = np.minimum(np.maximum(qx[:, :, solid], qy[:, :, solid]), 0)
    for q in (qx, qy):
        np.maximum(q, 0, out=q)
        q *= q
    qx += qy
    value = np.sqrt(qx, out=qx)
    value[:, :, solid] += within
    value -= r

    leaf = owner[item]
    first = _starts(tile, leaf)
    value = np.minimum.reduceat(value, first, axis=2)
    tile, leaf = tile[first], leaf[first]
    p = polygon_of[leaf]
    poly = np.flatnonzero(p >= 0)
    if len(poly):
        t = tile[poly]
        odd = inside.at(p[poly], top[t] + steps[:, None], left[t] + steps[None])
        value[:, :, poly] *= np.where(odd, np.float32(-1), np.float32(1))
    net = net_of[leaf]
    first = _starts(tile, net)
    value = np.minimum.reduceat(value, first, axis=2)
    tile, net = tile[first], net[first]

    first = _starts(tile)
    count = np.diff(np.append(first, len(tile)))
    distance = value[:, :, first]
    nearest = np.broadcast_to(net[first], distance.shape).copy()
    other = np.full_like(distance, np.inf)
    for k in range(1, count.max()):
        some = np.flatnonzero(count > k)
        new, d, o = value[:, :, first[some] + k], distance[:, :, some], other[:, :, some]
        closer = new < d
        other[:, :, some] = np.where(closer, d, np.minimum(o, new))
        distance[:, :, some] = np.where(closer, new, d)
        nearest[:, :, some] = np.where(closer, net[first[some] + k], nearest[:, :, some])
    return distance, nearest, other
