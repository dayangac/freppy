from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

from ....ingest import load
from ....parts.placed import shape_of
from ..errors import ConvertError
from ..literal import read, skip
from ..model import Component, Mark
from .build import component

_TAG = re.compile(r"<(/?)([A-Za-z][\w.]*)")
_ATTR = re.compile(r"[A-Za-z_][\w-]*")
_EXPORT = re.compile(r"(?:const|function)\s+([A-Za-z_$][\w$]*)")
_PADS = {"smtpad": "pcb_smtpad", "platedhole": "pcb_plated_hole", "hole": "pcb_hole"}
_DRAWN = {"silkscreenpath", "courtyardoutline"}
_IGNORED = {"footprint", "chip", "silkscreentext", "fabricationnotetext", "fabricationnotepath"}


def _attributes(text: str, at: int) -> tuple[dict[str, Any], int]:
    """Attributes of a tag. A value that is code, such as `{props.x}`, becomes None."""
    out: dict[str, Any] = {}
    while True:
        at = skip(text, at)
        if text.startswith("/>", at):
            return out | {"/": True}, at + 2
        if text[at : at + 1] == ">":
            return out, at + 1
        if text.startswith("{...", at):
            at = text.find("}", at) + 1
            if not at:
                raise ConvertError("the file ends early")
            continue
        found = _ATTR.match(text, at)
        if not found:
            raise ConvertError("the file is not plain tscircuit code")
        at = skip(text, found.end())
        if text[at : at + 1] != "=":
            out[found[0]] = True
            continue
        at = skip(text, at + 1)
        if text[at : at + 1] == "{":
            inner = skip(text, at + 1)
            if text[inner : inner + 1] == "<":
                # A nested element such as `footprint={<footprint>`: its tags are read in turn.
                return out | {found[0]: "<"}, inner
            value, at = read(text, inner)
            at = skip(text, at)
            if text[at : at + 1] != "}":
                raise ConvertError(f"{found[0]} is computed, only written out values can be read")
            at += 1
        else:
            value, at = read(text, at)
        out[found[0]] = value


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)([A-Z])", r"_\1", name).lower()


def find(text: str) -> list[tuple[str, str]]:
    """Each `<footprint>` in a file with the name of the component around it."""
    found = []
    names = list(_EXPORT.finditer(text))
    for match in re.finditer(r"<footprint\b", text):
        end = text.find("</footprint>", match.start())
        if end < 0:
            continue
        before = [m for m in names if m.start() < match.start()]
        name = before[-1][1] if before else f"part_{len(found) + 1}"
        start = before[-1].start() if before else 0
        found.append((name, text[start : end + len("</footprint>")]))
    return found


def _labels(value: Any) -> dict[str, str]:
    out = {}
    for key, names in (value or {}).items() if isinstance(value, dict) else ():
        first = names[0] if isinstance(names, list) and names else names
        if isinstance(first, str):
            out[re.sub(r"^pin(?=\d+$)", "", key)] = first
    return out


def convert(name: str, text: str, source: str) -> Component:
    elements: list[dict[str, Any]] = [
        {"type": "source_component", "source_component_id": "s", "name": "U1"},
        {"type": "pcb_component", "pcb_component_id": "p", "source_component_id": "s",
         "center": {"x": 0, "y": 0}, "rotation": 0, "layer": "top"},
    ]  # fmt: skip
    labels, marks, yard, left_out = {}, [], [], []
    at = 0
    while found := _TAG.search(text, at):
        if found[1]:
            at = found.end()
            continue
        values, at = _attributes(text, found.end())
        tag = found[2]
        if "pinLabels" in values:
            labels = _labels(values["pinLabels"])
        if tag in _PADS:
            elements.append(_element(tag, values))
        elif tag in _DRAWN:
            route = values.get("route") or values.get("outline") or []
            points = [_xy(p) for p in route if isinstance(p, dict)]
            if tag == "courtyardoutline":
                yard = points
            elif len(points) > 1:
                width = _length(values.get("strokeWidth", 0.1))
                marks.append(Mark(points=points, width=width))
        elif tag not in _IGNORED:
            left_out.append(tag)
    if len(elements) == 2:
        raise ConvertError(f"{name} has no pads written out in the file")
    with tempfile.TemporaryDirectory(prefix="tsx-") as tmp:
        path = Path(tmp) / "part.circuit.json"
        path.write_text(json.dumps(elements), encoding="utf-8")
        shape = shape_of(load(path), "U1", source)
    if left_out:
        kinds = ", ".join(sorted(set(left_out)))[:120]
        shape.warnings.append(f"{len(left_out)} other elements are not converted: {kinds}")
    return component(
        name, shape.pads, source, names=labels, courtyard=yard, marks=marks, openings=False,
        warnings=[w for w in shape.warnings if "courtyard" not in w],
    )  # fmt: skip


def _length(value: Any) -> float:
    from ....ingest.tscircuit import _num

    return _num(value)


def _xy(point: dict) -> tuple[float, float]:
    return _length(point.get("x")), -_length(point.get("y"))


def _element(tag: str, values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"type": _PADS[tag], "pcb_component_id": "p"}
    for key, value in values.items():
        if key in ("pcbX", "pcbY"):
            out[key[-1].lower()] = value
        elif key == "pcbRotation":
            out["ccw_rotation"] = value
        elif key != "/":
            out[_snake(key)] = value
    if tag == "hole":
        if out.get("shape") in ("pill", "oval", "rect"):
            out["hole_shape"] = out.pop("shape")
            out["hole_width"], out["hole_height"] = out.pop("width", 0), out.pop("height", 0)
        else:
            size = _length(out.pop("diameter", 0)) or 2 * _length(out.pop("radius", 0))
            out["hole_shape"], out["hole_diameter"] = "circle", size
    elif tag == "platedhole":
        out.setdefault("shape", "circle")
    else:
        out.setdefault("layer", "top")
    out.setdefault("x", 0)
    out.setdefault("y", 0)
    hints = out.get("port_hints")
    if isinstance(hints, str):
        out["port_hints"] = [hints]
    return out
