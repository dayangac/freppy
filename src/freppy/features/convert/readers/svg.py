from __future__ import annotations

import math
import re
from dataclasses import replace

import numpy as np

from ..errors import ConvertError
from ..lands import Hole, Land, covered, fine_arc, region
from .xml import parse

_NS = "{http://www.w3.org/2000/svg}"
_STEP = re.compile(r"([A-Za-z])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def _arc(a, r: float, sweep: int, b):
    """The short arc from a to b, following the SVG rules for a circle."""
    chord = math.dist(a, b)
    r = max(r, chord / 2)
    if chord < 1e-12:
        return [b]
    middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    away = math.sqrt(max(r * r - chord * chord / 4, 0))
    nx, ny = -(b[1] - a[1]) / chord, (b[0] - a[0]) / chord
    sign = 1 if sweep else -1
    centre = (middle[0] + sign * nx * away, middle[1] + sign * ny * away)
    first = math.atan2(a[1] - centre[1], a[0] - centre[0])
    turn = math.atan2(b[1] - centre[1], b[0] - centre[0]) - first
    turn = turn % math.tau if sweep else -(-turn % math.tau)
    return fine_arc(centre, r, first, turn)[1:]


def loops(text: str) -> list[list[tuple[float, float]]]:
    out: list[list[tuple[float, float]]] = []
    command, values = "", []
    for match in _STEP.finditer(text):
        if match[1]:
            command, values = match[1], []
            if command not in "MLAZ":
                raise ConvertError(f"the drawing uses the path command {command}")
            continue
        values.append(float(match[2]))
        if len(values) < (7 if command == "A" else 2):
            continue
        end = (values[-2], values[-1])
        if command == "M":
            out.append([end])
            command = "L"
        elif command == "L":
            out[-1].append(end)
        else:
            out[-1] += _arc(out[-1][-1], values[0], int(values[4]), end)
        values = []
    return out


def lands(text: str) -> list[Land]:
    """The pads of a drawing that marks them with `data-pad`."""
    from .svgpcb import slot

    found: dict[tuple, dict] = {}
    order: list[tuple[str, dict]] = []
    holes = []
    for path in parse(text).iter(f"{_NS}path"):
        kind, number = path.get("class"), path.get("data-pad", "")
        if kind == "pad":
            shape, side = path.get("d", ""), path.get("data-layer", "")[:-3]
            entry = found.get((number, shape))
            if entry is None or side in entry["sides"]:
                entry = {"loops": loops(shape), "sides": set()}
                found[number, shape] = entry
                order.append((number, entry))
            entry["sides"].add(side)
        elif kind == "hole":
            ring = loops(path.get("d", ""))[0]
            holes.append((number, slot(ring), path.get("data-plated") == "true"))
    return _by_hole(order, holes)


def _by_hole(order: list[tuple[str, dict]], holes: list[tuple[str, Hole, bool]]) -> list[Land]:
    pads = [Land(n, (region(e["loops"]),), frozenset(e["sides"])) for n, e in order]
    for number, hole, plated in holes:
        at = np.array([[hole.x, hole.y]])
        fits = [i for i, p in enumerate(pads)
                if p.number == number and not p.hole and covered(p.regions, at)[0]]  # fmt: skip
        if fits:
            # Thermal vias lie on a larger pad of the same number; the smallest one is theirs.
            i = min(fits, key=lambda i: (round(np.ptp(pads[i].edge[:, :2], axis=0).prod(), 6),
                                         math.dist(pads[i].centre, at[0])))  # fmt: skip
            pads[i] = replace(pads[i], hole=hole, plated=plated)
        else:
            pads.append(Land(number, (), frozenset(), hole, plated))
    return pads
