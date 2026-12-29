from __future__ import annotations

import math
from itertools import pairwise

from ....export.sexpr import Raw, dump, n, points_node
from ....ingest.pad_shapes import polygon_anchor
from ....models import Pad
from ....parts import outline as o
from ....parts.kicad import pad_extent, pad_loops
from ..lands import NEAR, bare, sides_of
from ..model import Component, plain

# KiCad 8; every newer release reads it.
VERSION = 20240108
_LAYER = {"silk": "F.SilkS", "fab": "F.Fab"}


def _effects(size: float = 1) -> list:
    return n("effects", n("font", n("size", size, size), n("thickness", 0.15 * size)))


def _property(name: str, value: str, y: float, layer: str, hidden: bool = False) -> list:
    hide = [n("hide", Raw("yes"))] if hidden else []
    return n("property", name, value, n("at", 0.0, y, 0.0), n("layer", layer), *hide, _effects())


def _stroke(width: float) -> list:
    return n("stroke", n("width", width), n("type", Raw("solid")))


def _room(pad: Pad, x: float, y: float) -> float:
    """How far a point lies inside the pad's own outlines, or 0 outside."""
    from ....frep import Polygon

    inside = [-float(Polygon((tuple(q),)).distance(x, y)) for q in pad.polygons if len(q) > 2]
    return max([0.0, *inside])


def _pad(pad: Pad, layers: list[str], name: str) -> list:
    short = min(pad.width, pad.height)
    dx, dy = o.turn(*pad.drill_offset, pad.rotation) if pad.drill else (0.0, 0.0)
    offset = (-pad.drill_offset[0], -pad.drill_offset[1]) if pad.drill else (0.0, 0.0)
    size = (pad.width, pad.height)
    extra: list = []
    if pad.polygons:
        shape = "custom"
        # The anchor adds copper, so it stays well inside what is there.
        if not pad.drill and _room(pad, 0, 0) < 0.001:
            offset = tuple(-v for v in polygon_anchor(max(pad.polygons, key=o.area)))
            dx, dy = o.turn(-offset[0], -offset[1], pad.rotation)
        round_ = max(round(1.8 * _room(pad, -offset[0], -offset[1]), 3), 0.001)
        size = (min(round_, short), min(round_, short))
        shifted = [[(x + offset[0], y + offset[1]) for x, y in q] for q in pad.polygons]
        extra = [
            n("options", n("clearance", Raw("outline")), n("anchor", Raw("circle"))),
            n("primitives", *(
                n("gr_poly", points_node(q), n("width", 0.0), n("fill", Raw("yes")))
                for q in shifted if len(q) > 2
            )),
        ]  # fmt: skip
        offset = (0.0, 0.0)
    elif pad.corner >= short / 2 - NEAR:
        shape = "circle" if abs(pad.width - pad.height) < NEAR else "oval"
    elif pad.corner > NEAR:
        shape = "roundrect"
        extra = [n("roundrect_rratio", Raw(f"{pad.corner / short:.9f}"))]
    else:
        shape = "rect"
    drill = []
    if pad.drill:
        high = pad.drill_height or pad.drill
        slot = [Raw("oval"), pad.drill, high] if abs(high - pad.drill) > NEAR else [pad.drill]
        moved = [n("offset", *offset)] if max(map(abs, offset)) > NEAR else []
        drill = [n("drill", *slot, *moved)]
    kind = "smd" if not pad.drill else "thru_hole" if pad.plated else "np_thru_hole"
    return n(
        "pad", pad.number, Raw(kind), Raw(shape),
        n("at", pad.x + dx, pad.y + dy, *([pad.rotation % 360] if pad.rotation % 360 else [])),
        n("size", *size), *drill, n("layers", *layers), *extra,
        *([n("pinfunction", name)] if name else []),
    )  # fmt: skip


def _layers(pad: Pad, given: bool) -> list[str]:
    if given:
        return pad.layers
    if pad.drill:
        return ["*.Mask"] if bare(pad) else ["*.Cu", "*.Mask"]
    sides = [s for s in ("F", "B") if s in sides_of(pad.layers)]
    return [f"{s}.{kind}" for s in sides or ["F"] for kind in ("Cu", "Mask", "Paste")]


def write(part: Component, *, status: str = "") -> tuple[str, list[str]]:
    shape = part.shape
    given = part.openings
    notes = (
        [] if given else ["mask and paste openings were not given; they are as large as the pads"]
    )
    _, y0, _, y1 = o.box([p for pad in shape.pads for q in pad_loops(pad) for p in q])
    if shape.courtyard:
        y0, y1 = min(y for _, y in shape.courtyard), max(y for _, y in shape.courtyard)
    items = [
        _property("Reference", "REF**", y0 - 1, "F.SilkS"),
        _property("Value", shape.name, y1 + 1, "F.Fab"),
    ]
    if shape.mpn:
        items.append(_property("MPN", shape.mpn, 0, "F.Fab", True))
    if status:
        items.append(_property("Status", status, 0, "F.Fab", True))
    mounted = [p for p in shape.pads if p.drill and p.plated]
    if mounted or any(not p.drill and sides_of(p.layers) for p in shape.pads):
        items.append(n("attr", Raw("through_hole" if mounted else "smd")))
    for mark in part.marks:
        layer = _LAYER[mark.layer]
        points = mark.points + (mark.points[:1] if mark.closed else [])
        items += [
            n("fp_line", n("start", *a), n("end", *b), _stroke(mark.width), n("layer", layer))
            for a, b in pairwise(points)
            if math.dist(a, b) > NEAR
        ]
    guessed = any("no courtyard" in w for w in shape.warnings)
    yard = shape.courtyard or pad_extent(shape.pads, 0.25)
    if guessed or not shape.courtyard:
        notes.append("the source has no courtyard; this one is the pads plus 0.25 mm")
    items.append(
        n("fp_poly", points_node(yard), _stroke(0.05), n("fill", Raw("none")),
          n("layer", "F.CrtYd"))
    )  # fmt: skip
    items += [_pad(p, _layers(p, given), shape.pin_names.get(p.number, "")) for p in shape.pads]
    about = plain(part.description, 300)
    node = n(
        "footprint", shape.name.replace("/", "_").replace(":", "_"), n("version", Raw(str(VERSION))),
        n("generator", "freppy"), n("layer", "F.Cu"), *([n("descr", about)] if about else []),
        *items,
    )  # fmt: skip
    return dump(node) + "\n", notes
