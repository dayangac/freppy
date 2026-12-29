from __future__ import annotations

import re

from ..errors import ConvertError
from ..lands import Hole
from ..literal import read
from ..model import Component
from .build import bare_hole, component, pad_from_loops

INCH = 25.4
_START = re.compile(
    r"(?:(?:const|let|var)\s+([\w$]+)\s*=\s*)?(?:[\w$.]+\.)?footprint\s*\(\s*(?=\{)"
)
_STEP = re.compile(r"([MLHVZmlhvz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|([^\s,])")
_CUT = re.compile(r"(.+)_(plated|bare)_cut$")


def path_loops(text: str) -> list[list[tuple[float, float]]]:
    """Straight SVG paths. Curves are refused, because SVG-PCB writes none."""
    loops: list[list[tuple[float, float]]] = []
    command, numbers = "", []
    x = y = 0.0
    for match in _STEP.finditer(text):
        if match[3]:
            raise ConvertError(f"a pad outline has something other than lines: {match[3]!r}")
        if match[1]:
            command = match[1]
            numbers = []
            continue
        numbers.append(float(match[2]))
        need = 1 if command in "HhVv" and command else 2
        if not command or len(numbers) < need:
            continue
        base = (x, y) if command.islower() else (0.0, 0.0)
        if command in "Hh":
            x = base[0] + numbers[0]
        elif command in "Vv":
            y = base[1] + numbers[0]
        else:
            x, y = base[0] + numbers[0], base[1] + numbers[1]
        if command in "Mm":
            loops.append([])
            command = "L" if command == "M" else "l"
        if not loops:
            raise ConvertError("a pad outline does not start with a move")
        loops[-1].append((x, y))
        numbers = []
    return [q for q in loops if len(q) > 2]


def find(text: str) -> dict[str, dict]:
    """The footprints in a file by name, as written."""
    stripped = text.strip()
    if stripped.startswith("{"):
        return {"part": read(stripped)[0]}
    found = {}
    for match in _START.finditer(text):
        try:
            value = read(text, match.end())[0]
        except ConvertError:
            continue
        name = match[1] or f"part_{len(found) + 1}"
        if isinstance(value, dict) and value:
            found.setdefault(name, value)
    return found


def _pair(value: object) -> tuple[float, float]:
    if not (isinstance(value, list) and len(value) == 2
            and all(isinstance(v, (int, float)) for v in value)):  # fmt: skip
        raise ConvertError("a pad has no position")
    return value[0] * INCH, -value[1] * INCH


def convert(name: str, entries: dict, source: str) -> Component:
    pads, names, holes = [], {}, {}
    rows = []
    for key, pad in entries.items():
        if not isinstance(pad, dict) or not isinstance(pad.get("shape"), str):
            raise ConvertError(f"{key[:40]!r} is not an SVG-PCB pad")
        x, y = _pair(pad.get("pos"))
        loops = [[(x + a * INCH, y - b * INCH) for a, b in q] for q in path_loops(pad["shape"])]
        layers = [v for v in pad.get("layers") or [] if isinstance(v, str)]
        if "Thru.Hole" in layers or _CUT.fullmatch(key):
            base = _CUT.sub(r"\1", key)
            holes.setdefault(base, []).append((loops, not key.endswith("_bare_cut")))
            continue
        rows.append((key, pad, (x, y), loops, layers))
    for key, pad, at, loops, layers in rows:
        index = pad.get("index")
        number = str(index) if isinstance(index, (int, str)) and index else key
        if number != key and index and not re.fullmatch(rf"({re.escape(number)}|NC)(_\d+)?", key):
            names[number] = key
        if index == "":
            number = ""
        hole, plated = None, True
        drill = pad.get("drill")
        if isinstance(drill, dict) and isinstance(drill.get("diameter"), (int, float)):
            size = drill["diameter"] * INCH
            hole, plated = Hole(*at, size, size), drill.get("plated") is not False
        elif isinstance(drill, (int, float)) and not isinstance(drill, bool):
            hole = Hole(*at, drill * INCH, drill * INCH)
        elif holes.get(key):
            cut, plated = holes.pop(key)[0]
            hole = slot(cut[0])
        copper = [n for n in layers if n.endswith(".Cu")]
        if not copper:
            if hole:
                pads.append(bare_hole(hole, number))
            continue
        pads.append(pad_from_loops(number, loops, layers, hole, plated))
    for loops in (c for found in holes.values() for c, _ in found):
        pads.append(bare_hole(slot(loops[0])))
    return component(name, pads, source, names=names, openings=False)


def slot(loop) -> Hole:
    """A slot from its outline: the longest way through it and the width across."""
    import math

    import numpy as np

    p = np.asarray(loop, float)
    middle = (p.min(axis=0) + p.max(axis=0)) / 2
    d = p - middle
    far = np.hypot(*d.T)
    ends = d[far > far.max() - 1e-6 * max(1.0, far.max())]
    # A round end has its two farthest points beside the axis or on it; their mean is on it.
    ends = np.where((ends @ ends[0] < 0)[:, None], -ends, ends)
    axis = ends.mean(axis=0)
    axis = axis / np.hypot(*axis)
    along, across = np.abs(d @ axis).max() * 2, np.abs(d @ [axis[1], -axis[0]]).max() * 2
    angle = -math.degrees(math.atan2(axis[1], axis[0])) % 180
    if along - across < 1e-3:
        angle, along = 0.0, float(far.max()) * 2
        across = along
    return Hole(*middle.tolist(), float(along), float(across), angle)
