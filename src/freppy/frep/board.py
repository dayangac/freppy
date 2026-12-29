from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np

from freppy.models import Copper as Drawing
from freppy.models import Design, Pad

from .boxes import Boxes
from .grid import contours
from .nodes import (
    MANY_EDGES,
    Bounds,
    Capsule,
    Circle,
    Node,
    Polygon,
    Rect,
    Rotate,
    Tag,
    Translate,
    Union,
)

_COPPER = re.compile(r"^(.+\.Cu|top|bottom|inner\d+)$")
_KNOWN_SHAPES = {"rect", "circle", "oval", "pill", "roundrect", "rounded_rect"}


@dataclass(frozen=True)
class Copper:
    """One conductor. A via or plated pad is a single item that spans several layers."""

    kind: str
    node: Node
    layers: tuple[str, ...]
    net: str | None = None
    ref: str | None = None
    pin: str | None = None
    exact: bool = True
    anchors: tuple[tuple[float, float], ...] = ()

    @property
    def identity(self) -> str:
        if self.kind == "pad" and self.pin:
            return f"pad {self.ref}.{self.pin}"
        where = " ".join(f"{v:.3f}" for v in self.node.bounds())
        return f"{self.kind} {self.ref or ''} {where} {','.join(self.layers)}"

    @property
    def label(self) -> str:
        net = f" [{self.net}]" if self.net else " [no net]"
        if self.kind == "pad":
            return f"pad {self.ref}.{self.pin or '?'}{net}"
        return f"{self.kind}{net}"


@dataclass(frozen=True)
class ZoneOutline:
    """A zone's drawn border, never treated as copper. A saved fill is in `BoardField.copper`."""

    node: Polygon
    layers: tuple[str, ...]
    net: str | None = None
    filled: bool = False


@dataclass(frozen=True)
class Drill:
    node: Node
    plated: bool
    ref: str | None = None
    pin: str | None = None
    net: str | None = None


@dataclass(frozen=True)
class BoardField:
    """A board as tagged distance fields, in millimetres with y pointing down."""

    name: str
    layers: tuple[str, ...]
    copper: tuple[Copper, ...] = ()
    zones: tuple[ZoneOutline, ...] = ()
    drills: tuple[Drill, ...] = ()
    outline: Polygon | None = None
    nets: dict[str, frozenset[tuple[str, str]]] = field(default_factory=dict)
    skipped: tuple[str, ...] = ()

    @cached_property
    def _index(self) -> dict[tuple[str, str | None], list[Node]]:
        index = defaultdict(list)
        for item in self.copper:
            for layer in item.layers:
                tag = Tag(item.net, item.ref, item.pin, layer, item.kind)
                index[layer, item.net].append(replace(item.node, tag=tag))
        return dict(index)

    @cached_property
    def _layer_fields(self) -> dict[str, Union]:
        nodes = defaultdict(list)
        for (layer, _), items in self._index.items():
            nodes[layer] += items
        return {layer: Union(tuple(items)) for layer, items in nodes.items()}

    def layer(self, layer: str) -> Union | None:
        """All copper on a layer. `owner` says which pad or net each point is nearest to."""
        return self._layer_fields.get(layer)

    def net(self, layer: str, net: str | None) -> Union | None:
        nodes = self._index.get((layer, net))
        return Union(tuple(nodes)) if nodes else None

    def pad(self, ref: str, pin: str, layer: str | None = None) -> Union | None:
        found = [
            replace(c.node, tag=Tag(c.net, c.ref, c.pin, layer, c.kind))
            for c in self.copper
            if (c.kind, c.ref, c.pin) == ("pad", ref, pin) and (not layer or layer in c.layers)
        ]
        return Union(tuple(found)) if found else None

    def bounds(self) -> Bounds:
        nodes = [self.outline] if self.outline else []
        nodes += [c.node for c in self.copper] + [z.node for z in self.zones]
        return Union(tuple(nodes)).bounds() if nodes else (0.0, 0.0, 0.0, 0.0)

    @cached_property
    def pieces(self) -> Pieces:
        return Pieces.of([c.node for c in self.copper])


@dataclass(frozen=True)
class Pieces:
    """Shapes broken into boxes for bulk distance work. Polygons give one box per edge.

    `probes` are boxes enough to tell whether a shape that crosses no edge lies inside another.
    """

    boxes: Boxes
    owner: np.ndarray
    polygons: tuple[tuple[int, Polygon], ...]
    probes: np.ndarray

    @staticmethod
    def of(nodes: list[Node]) -> Pieces:
        rows, owner, polygons, edges = [], [], [], []
        for i, node in enumerate(nodes):
            for leaf in node.leaves:
                if row := leaf.box():
                    rows.append(row)
                    owner.append(i)
                    continue
                if not isinstance(leaf, Polygon):
                    leaf = Polygon(tuple(tuple(map(tuple, c)) for c in contours(leaf, 0.02)))
                sides = leaf.edge_boxes
                edges.append(np.stack([getattr(sides, k) for k in "xyuvabr"], axis=1))
                polygons.append((i, leaf))
        probes, at = [np.arange(len(rows))], len(rows)
        for _, leaf in polygons:
            sizes = [len(loop) for loop in leaf.loops]
            starts = np.cumsum([0, *sizes[:-1]])
            count = sum(sizes)
            probes.append(at + (starts if count > MANY_EDGES else np.arange(count)))
            at += count
        owners = [np.array(owner, dtype=int)]
        owners += [np.full(len(e), i) for (i, _), e in zip(polygons, edges, strict=True)]
        table = np.concatenate([np.array(rows, dtype=float).reshape(-1, 7), *edges])
        return Pieces(
            Boxes(*table.T), np.concatenate(owners), tuple(polygons), np.concatenate(probes)
        )


def _stack_order(names: list[str]) -> tuple[str, ...]:
    def key(name: str):
        number = re.search(r"\d+", name)
        if name in ("F.Cu", "top"):
            return (0, 0)
        if name in ("B.Cu", "bottom"):
            return (2, 0)
        return (1, int(number[0]) if number else 0)

    return tuple(sorted(dict.fromkeys(names), key=key))


def _expand(names: list[str], stack: tuple[str, ...]) -> tuple[str, ...]:
    found = set()
    for name in names:
        if name == "*.Cu":
            found |= set(stack)
        elif name == "F&B.Cu":
            found |= {"F.Cu", "B.Cu"}
        else:
            found.add(name)
    return tuple(layer for layer in stack if layer in found)


def _pad_shape(pad: Pad) -> tuple[Node, bool]:
    """Pad copper in board coordinates, and whether the source described it fully."""
    # Boards turn counter-clockwise on a y-down screen; the kernel turns +x towards +y.
    angle = -pad.rotation
    if pad.polygons:
        loops = [Polygon((tuple(p),)) for p in pad.polygons if len(p) > 2]
        if loops:
            shape = loops[0] if len(loops) == 1 else Union(tuple(loops))
            moved = Union((Translate(Rotate(shape, angle), pad.x, pad.y),)).leaves
            return (moved[0] if len(moved) == 1 else Union(moved)), True
    short = min(pad.width, pad.height)
    if pad.shape == "circle":
        return Circle(pad.x, pad.y, short / 2), True
    radius = short / 2 if pad.shape in ("oval", "pill") else min(max(pad.corner, 0), short / 2)
    known = pad.shape in _KNOWN_SHAPES and (pad.shape != "roundrect" or pad.corner > 0)
    return Rect(pad.x, pad.y, pad.width, pad.height, angle, radius), known


def _pad_drill(pad: Pad) -> Node | None:
    if not pad.drill or pad.drill <= 0:
        return None
    height = pad.drill_height or pad.drill
    hole = Rect(*pad.drill_offset, pad.drill, height, 0, min(pad.drill, height) / 2)
    return Union((Translate(Rotate(hole, -pad.rotation), pad.x, pad.y),)).leaves[0]


def from_design(design: Design) -> BoardField:
    board = design.board
    nets: dict[str, set[tuple[str, str]]] = {
        n.name: {(node.ref, node.pin) for node in n.nodes} for n in design.nets if n.name
    }
    if board is None:
        return BoardField(design.name, (), nets={k: frozenset(v) for k, v in nets.items()})
    declared = {pin: name for name, pins in nets.items() for pin in pins}
    used = [
        *board.layers,
        *(t.layer for t in board.tracks),
        *(c.layer for c in board.copper),
        *(name for o in (*board.pads, *board.vias, *board.zones) for name in o.layers),
    ]
    stack = _stack_order([n for n in used if _COPPER.match(n) and n[0] != "*" and "&" not in n])

    copper, drills, zones, skipped = [], [], [], []

    def add(what: str, build):
        try:
            build()
        except ValueError as e:
            skipped.append(f"{what}: {e}")

    def add_pad(pad: Pad):
        net = pad.net or declared.get((pad.ref, pad.number))
        hole = _pad_drill(pad)
        if hole:
            drills.append(Drill(hole, pad.plated, pad.ref, pad.number, net))
        layers = _expand(pad.layers, stack)
        bare = hole and not pad.plated and not pad.polygons
        if bare and max(pad.width, pad.height) <= max(pad.drill, pad.drill_height or 0) + 1e-6:
            layers = ()
        if not layers:
            return
        if net and pad.number:
            nets.setdefault(net, set()).add((pad.ref, pad.number))
        node, exact = _pad_shape(pad)
        # Copper on several layers of an unplated hole is not joined through it.
        groups = [layers] if pad.plated else [(layer,) for layer in layers]
        for group in groups:
            copper.append(
                Copper("pad", node, group, net, pad.ref, pad.number, exact, ((pad.x, pad.y),))
            )

    def add_track(t):
        layers = _expand([t.layer], stack)
        if layers:
            node = Capsule(t.x1, t.y1, t.x2, t.y2, t.width)
            ends = ((t.x1, t.y1), (t.x2, t.y2))
            copper.append(Copper("track", node, layers, t.net or None, anchors=ends))

    def add_via(v):
        span = [stack.index(n) for n in _expand(v.layers, stack)] or [0, len(stack) - 1]
        layers = stack[min(span) : max(span) + 1]
        node = Circle(v.x, v.y, v.size / 2)
        copper.append(Copper("via", node, layers, v.net or None, anchors=((v.x, v.y),)))
        if v.drill > 0:
            drills.append(Drill(Circle(v.x, v.y, v.drill / 2), True, net=v.net or None))

    def add_zone(z):
        if z.keepout:
            return
        fills = {layer: loops for layer, loops in z.filled.items() if layer in stack}
        for layer, loops in fills.items():
            for loop in loops:
                add(
                    f"fill of zone on {z.net}",
                    lambda a=layer, b=loop: add_fill(a, b, z.net or None),
                )
        node = Polygon((tuple(z.polygon),))
        filled = any(fills.values())
        zones.append(ZoneOutline(node, _expand(z.layers, stack), z.net or None, filled))

    def add_fill(layer: str, loop, net: str | None):
        copper.append(Copper("zone", Polygon((tuple(loop),)), (layer,), net))

    def add_drawing(d: Drawing):
        for layer in _expand([d.layer], stack):
            node = Polygon((tuple(d.polygon),))
            copper.append(Copper("drawing", node, (layer,), d.net or None, d.ref or None))

    for pad in board.pads:
        add(f"pad {pad.ref}.{pad.number}", lambda p=pad: add_pad(p))
    for track in board.tracks:
        add(f"track at {track.x1}, {track.y1}", lambda t=track: add_track(t))
    for via in board.vias:
        add(f"via at {via.x}, {via.y}", lambda v=via: add_via(v))
    for zone in board.zones:
        add(f"zone on {zone.net}", lambda z=zone: add_zone(z))
    for drawing in board.copper:
        add(f"drawing on {drawing.layer}", lambda d=drawing: add_drawing(d))

    loops = tuple(tuple(loop) for loop in board.outline if len(loop) > 2)
    skipped += ["outline: open or degenerate loop"] * (len(board.outline) - len(loops))
    return BoardField(
        name=design.name,
        layers=stack,
        copper=tuple(copper),
        zones=tuple(zones),
        drills=tuple(drills),
        outline=Polygon(loops) if loops else None,
        nets={k: frozenset(v) for k, v in nets.items()},
        skipped=tuple(skipped),
    )
