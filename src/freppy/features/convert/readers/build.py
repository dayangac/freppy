from __future__ import annotations

import math

import numpy as np

from ....ingest.pad_shapes import polygon_anchor
from ....models import Pad, PartShape
from ....parts import outline as o
from ....parts.kicad import pad_extent
from ..errors import ConvertError
from ..lands import Hole, covered, fine_rect, pad_regions, solid
from ..model import Component, Mark

CLOSE = 0.0015


def _simple(loop) -> tuple[str, float, float, float, float] | None:
    """A loop that is a plain rectangle or circle, as shape, centre and size."""
    x0, y0, x1, y1 = o.box(loop)
    x, y, w, h = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0
    corners = {(round(a, 5), round(b, 5)) for a, b in loop}
    if corners == {(round(a, 5), round(b, 5)) for a in (x0, x1) for b in (y0, y1)}:
        return "rect", x, y, w, h
    if len(loop) >= 12 and abs(w - h) < CLOSE:
        r = max(math.dist((x, y), p) for p in loop)
        middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                   for a, b in zip(loop, loop[1:] + loop[:1], strict=True)]  # fmt: skip
        if min(math.dist((x, y), p) for p in [*loop, *middles]) > r - CLOSE:
            return "circle", x, y, 2 * r, 2 * r
    return None


def pad_from_loops(
    number: str, loops: list, layers: list[str], hole: Hole | None = None, plated: bool = True,
    *, evenodd: bool = True,
) -> Pad:  # fmt: skip
    """A pad from outlines in the part's frame."""
    loops = [[(float(x), float(y)) for x, y in q] for q in loops]
    loops = [q[:-1] if len(q) > 1 and math.dist(q[0], q[-1]) < 1e-7 else q for q in loops]
    loops = [q for q in loops if len(q) > 2 and o.area(q) > 1e-7]
    loops = solid(loops) if evenodd else loops
    if not loops:
        raise ConvertError(f"pad {number or '(no number)'} has no area")
    simple = _simple(loops[0]) if len(loops) == 1 else None
    if simple:
        shape, x, y, width, height = simple
        polygons = []
    else:
        shape = "custom"
        x, y = polygon_anchor(max(loops, key=o.area))
        x0, y0, x1, y1 = o.box([p for q in loops for p in q])
        width, height = x1 - x0, y1 - y0
        polygons = [[(round(a - x, 7), round(b - y, 7)) for a, b in q] for q in loops]
    pad = Pad(
        ref="", number=number, x=x, y=y, width=width, height=height, shape=shape, layers=layers,
        corner=width / 2 if shape == "circle" else 0, polygons=polygons, plated=plated,
    )  # fmt: skip
    if hole:
        put_hole(pad, hole)
    return pad


def put_hole(pad: Pad, hole: Hole) -> None:
    """Drill a pad. A slot has to follow the pad's own axes, so an outline takes its angle."""
    turn = (hole.angle - pad.rotation) % 180
    wide, high = hole.width, hole.height
    if not hole.round:
        if abs(turn - 90) < 1e-6:
            wide, high = high, wide
        elif min(turn, 180 - turn) > 1e-6:
            if not pad.polygons:
                pad.polygons = [fine_rect(pad.width, pad.height, pad.corner)]
                pad.shape, pad.corner = "custom", 0
            pad.polygons = [[o.turn(x, y, -turn) for x, y in q] for q in pad.polygons]
            pad.rotation = (pad.rotation + turn) % 360
    pad.drill = wide
    pad.drill_height = None if hole.round else high
    pad.drill_offset = o.turn(hole.x - pad.x, hole.y - pad.y, -pad.rotation)


def bare_hole(hole: Hole, number: str = "") -> Pad:
    pad = Pad(
        ref="", number=number, x=hole.x, y=hole.y, width=hole.width, height=hole.height,
        rotation=hole.angle, corner=min(hole.width, hole.height) / 2, layers=["*.Mask"],
        shape="circle" if hole.round else "oval", drill=hole.width, plated=False,
        drill_height=None if hole.round else hole.height,
    )  # fmt: skip
    return pad


def component(
    name: str, pads: list[Pad], source: str, *, names: dict[str, str] | None = None,
    courtyard: list | None = None, marks: list[Mark] | None = None, warnings: list[str] | None = None,
    **more,
) -> Component:  # fmt: skip
    warnings = list(warnings or [])
    if not pads:
        raise ConvertError(f"{name} has no pads")
    if not courtyard:
        courtyard = pad_extent(pads, 0.25)
        warnings.append("no courtyard in the source, pad extent plus 0.25 mm is used")
    shape = PartShape(
        name=name[:200] or "part", pads=pads, courtyard=courtyard, pin_names=names or {},
        source=source, warnings=warnings,
    )  # fmt: skip
    return Component(shape=shape, marks=marks or [], **more)


def holder(pads: list[Pad], number: str, hole: Hole) -> Pad | None:
    """The pad a hole belongs to: the smallest free one of that number around it."""
    fits = [
        p for p in pads
        if p.number == number and not p.drill
        and covered(pad_regions(p), np.array([[hole.x, hole.y]]))[0]
    ]  # fmt: skip
    return min(
        fits, default=None,
        key=lambda p: (round(p.width * p.height, 6), math.hypot(p.x - hole.x, p.y - hole.y)),
    )  # fmt: skip
