from __future__ import annotations

import json
import math
import re
from typing import Any

from ....models import Pad
from ....parts import outline as o
from ..errors import ConvertError
from ..lands import Hole
from ..model import Component, Mark
from .build import bare_hole, component, pad_from_loops

UNIT = 0.254
SIDES = {"1": "F", "2": "B", "11": "*"}
SILK, FAB = {"3"}, {"12", "13"}


def _num(text: Any, default: float | None = None) -> float:
    try:
        value = float(text)
    except (TypeError, ValueError):
        value = math.nan
    if math.isfinite(value):
        return value
    if default is None:
        raise ConvertError(f"{str(text)[:20]!r} in the file is not a number")
    return default


def _data(value: Any) -> dict:
    """`dataStr` is an object, or the same thing once more as text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            value = None
    return value if isinstance(value, dict) else {}


def _entries(data: Any) -> list[tuple[str, dict, dict]]:
    """Name, footprint and symbol of every part in a file."""
    if isinstance(data, dict) and isinstance(data.get("result"), (dict, list)):
        data = data["result"]
    if isinstance(data, dict) and isinstance(data.get("components"), dict):
        data = [v for v in data["components"].values() if isinstance(v, dict)]
    found = []
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict):
            continue
        detail = item.get("packageDetail")
        if isinstance(detail, dict):
            print_, symbol = _data(detail.get("dataStr")), _data(item.get("dataStr"))
            name = item.get("title") or detail.get("title")
        else:
            print_, symbol = _data(item.get("dataStr")) or item, {}
            name = item.get("title")
        shapes = print_.get("shape")
        if isinstance(shapes, list) and any(str(s).startswith("PAD~") for s in shapes):
            para = _data((print_.get("head") or {}).get("c_para")) if isinstance(
                print_.get("head"), dict) else {}  # fmt: skip
            name = str(name or para.get("package") or f"part_{len(found) + 1}")
            found.append((name, print_, symbol))
    return found


def is_easyeda(data: Any) -> bool:
    try:
        return bool(_entries(data))
    except (AttributeError, TypeError):
        return False


def find(data: Any) -> list[str]:
    return [name for name, _, _ in _entries(data)]


def _pairs(text: str) -> list[tuple[float, float]]:
    values = [_num(v) for v in re.split(r"[\s,]+", text.strip()) if v]
    return list(zip(values[::2], values[1::2], strict=False))


def _pin_names(symbol: dict) -> dict[str, str]:
    names = {}
    for shape in symbol.get("shape") or []:
        if not isinstance(shape, str) or not shape.startswith("P~"):
            continue
        parts = [p.split("~") for p in shape.split("^^")]
        if len(parts) > 4 and len(parts[3]) > 4 and len(parts[4]) > 4:
            name, number = parts[3][4].strip(), parts[4][4].strip()
            if number and name and name != number:
                names[number] = name
    return names


def _pad(row: list[str], x0: float, y0: float) -> Pad:
    row = row + [""] * (20 - len(row))
    kind, number, side = row[1], row[8], SIDES.get(row[6])
    if side is None:
        raise ConvertError(f"pad {number} is on layer {row[6][:10]}")
    x, y = (_num(row[2]) - x0) * UNIT, (_num(row[3]) - y0) * UNIT
    width, height = _num(row[4]) * UNIT, _num(row[5]) * UNIT
    radius, length = _num(row[9] or 0) * UNIT, _num(row[13] or 0, 0) * UNIT
    turn = _num(row[11] or 0, 0) % 360
    layers = [f"{side}.Cu", f"{side}.Mask"] + ([f"{side}.Paste"] if side != "*" else [])
    hole = None
    if radius > 0:
        slot = length > 0 and abs(length - 2 * radius) > 1e-6
        size = (2 * radius, 2 * radius)
        if slot:
            size = (length, 2 * radius) if width >= height else (2 * radius, length)
        hole = Hole(x, y, *size, turn)
    plated = row[15] != "N"
    if kind == "POLYGON":
        loop = [((a - x0) * UNIT, (b - y0) * UNIT) for a, b in _pairs(row[10])]
        return pad_from_loops(number, [loop], layers, hole, plated)
    corner = {"RECT": 0.0}.get(kind, min(width, height) / 2)
    if kind not in ("RECT", "ELLIPSE", "OVAL"):
        raise ConvertError(f"pad {number} has the unknown shape {kind[:20]!r}")
    pad = Pad(
        ref="", number=number, x=x, y=y, width=width, height=height, rotation=turn, corner=corner,
        shape="rect" if kind == "RECT" else "circle" if width == height else "oval", layers=layers,
        plated=plated,
    )  # fmt: skip
    if hole:
        pad.drill = hole.width
        pad.drill_height = None if hole.round else hole.height
    return pad


def convert(name: str, data: Any, source: str) -> Component:
    entry = next((e for e in _entries(data) if e[0] == name), None)
    if entry is None:
        raise ConvertError(f"no part {name[:80]!r} in the file")
    _, print_, symbol = entry
    head = print_.get("head") if isinstance(print_.get("head"), dict) else {}
    x0, y0 = _num(head.get("x"), 0), _num(head.get("y"), 0)
    pads, marks, left = [], [], {}
    for shape in print_["shape"]:
        row = str(shape).split("~")
        kind = row[0]
        if kind == "PAD":
            if len(row) < 10:
                raise ConvertError("a pad in the file is cut short")
            pads.append(_pad(row, x0, y0))
        elif kind == "HOLE":
            x, y, r = (_num(v) for v in row[1:4])
            pads.append(
                bare_hole(Hole((x - x0) * UNIT, (y - y0) * UNIT, 2 * r * UNIT, 2 * r * UNIT))
            )
        elif kind == "TRACK" and row[2] in SILK | FAB:
            points = [((a - x0) * UNIT, (b - y0) * UNIT) for a, b in _pairs(row[4])]
            if len(points) > 1:
                marks.append(_mark(row[2], points, _num(row[1]) * UNIT))
        elif kind == "CIRCLE" and row[5] in SILK | FAB:
            x, y, r, w = (_num(v) for v in row[1:5])
            ring = o.circle(((x - x0) * UNIT, (y - y0) * UNIT), max(r * UNIT, 0.001))
            marks.append(_mark(row[5], ring, w * UNIT, True))
        elif kind == "SVGNODE":
            left["3D models"] = left.get("3D models", 0) + 1
        else:
            word = "copper drawings" if len(row) > 2 and "1" in row[1:3] and kind in (
                "TRACK", "SOLIDREGION", "COPPERAREA", "RECT", "ARC") else "drawings"  # fmt: skip
            left[word] = left.get(word, 0) + 1
    warnings = [f"{n} {what} are not converted" for what, n in left.items() if what != "3D models"]
    para = _data(head.get("c_para"))
    return component(
        name, pads, source, names=_pin_names(symbol), marks=marks, warnings=warnings,
        description=str(para.get("package") or "")[:300],
        lost=["arcs in the silkscreen", "texts", "3D models"],
    )  # fmt: skip


def _mark(layer: str, points: list, width: float, closed: bool = False) -> Mark:
    return Mark(layer="silk" if layer in SILK else "fab", points=points,
                width=min(max(width, 0.01), 10), closed=closed)  # fmt: skip


__all__ = ["convert", "find", "is_easyeda"]
