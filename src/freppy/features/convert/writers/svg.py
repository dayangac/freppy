from __future__ import annotations

import math
from xml.sax.saxutils import quoteattr

from ....models import Pad
from ....parts import outline as o
from ..lands import NEAR, Hole, land_of, merged, moved, pad_regions
from ..model import Component, need_copper

COPPER, FAR, HOLE, EDGE = "#7d5a3c", "#3e2d1e", "#2846e1", "#6f6f6f"


def _n(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _rounded(x: float, y: float, width: float, height: float, corner: float, turn: float) -> str:
    """A rounded box with true arcs."""
    w, h = width / 2, height / 2
    r = min(corner, w, h)
    if r <= NEAR:
        return line_path(moved([(-w, -h), (w, -h), (w, h), (-w, h)], x, y, turn))
    points = [(-w + r, -h), (w - r, -h), (w, -h + r), (w, h - r), (w - r, h), (-w + r, h),
              (-w, h - r), (-w, -h + r)]  # fmt: skip
    p = [f"{_n(a)} {_n(b)}" for a, b in moved(points, x, y, turn)]
    arc = f"A{_n(r)} {_n(r)} 0 0 1 "
    return f"M{p[0]}L{p[1]}{arc}{p[2]}L{p[3]}{arc}{p[4]}L{p[5]}{arc}{p[6]}L{p[7]}{arc}{p[0]}Z"


def line_path(points, closed: bool = True) -> str:
    return "M" + "L".join(f"{_n(x)} {_n(y)}" for x, y in points) + ("Z" if closed else "")


def hole_path(h: Hole) -> str:
    return _rounded(h.x, h.y, h.width, h.height, min(h.width, h.height) / 2, h.angle)


def pad_path(pad: Pad) -> str:
    if pad.polygons:
        return "".join(map(line_path, merged(pad_regions(pad))))
    return _rounded(pad.x, pad.y, pad.width, pad.height, pad.corner, pad.rotation)


def write(part: Component) -> tuple[str, list[str]]:
    need_copper(part)
    shape = part.shape
    rows, holes, apertures = {"B": [], "F": []}, [], 0
    points = [p for land in map(land_of, shape.pads) for r in land.regions for q in r for p in q]
    for pad in shape.pads:
        land = land_of(pad)
        label = f"data-pad={quoteattr(pad.number)}"
        if name := shape.pin_names.get(pad.number):
            label += f" data-name={quoteattr(name)}"
        if not land.sides and not land.hole:
            apertures += 1
        for side in sorted(land.sides):
            fill = COPPER if side == "F" else FAR
            rows.setdefault(side, []).append(
                f'<path class="pad" {label} data-layer="{side}.Cu" fill="{fill}" '
                f'fill-rule="evenodd" d="{pad_path(pad)}"/>'
            )
        if h := land.hole:
            points += h.loop
            holes.append(f'<path class="hole" {label} data-plated="{str(pad.plated).lower()}" '
                         f'fill="{HOLE}" d="{hole_path(h)}"/>')  # fmt: skip
    yard = shape.courtyard
    x0, y0, x1, y1 = o.box(points + list(yard))
    x0, y0, x1, y1 = x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5
    body = [row for side in ["B", *sorted(set(rows) - {"F", "B"}), "F"] for row in rows[side]]
    body += holes
    for mark in part.marks:
        body.append(
            f'<path class="{mark.layer}" fill="none" stroke="#c4c4c4" '
            f'stroke-width="{_n(mark.width)}" d="{line_path(mark.points, mark.closed)}"/>'
        )
    if yard:
        body.append(f'<path class="courtyard" fill="none" stroke="{EDGE}" stroke-width="0.05" '
                    f'd="{line_path(yard)}"/>')  # fmt: skip
    width, height = _n(math.ceil((x1 - x0) * 1e3) / 1e3), _n(math.ceil((y1 - y0) * 1e3) / 1e3)
    lost = [f"{apertures} mask or paste pads without copper"] if apertures else []
    lost += ["mask and paste openings"] if part.openings else []
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" '
        f'viewBox="{_n(x0)} {_n(y0)} {width} {height}">\n<title>{_escape(part.name)}</title>\n'
        f'<rect x="{_n(x0)}" y="{_n(y0)}" width="{width}" height="{height}" fill="#000000"/>\n'
        + "\n".join(body) + "\n</svg>\n"
    ), lost  # fmt: skip


def _escape(text: str) -> str:
    from xml.sax.saxutils import escape

    return escape("".join(c for c in text if c >= " "))
