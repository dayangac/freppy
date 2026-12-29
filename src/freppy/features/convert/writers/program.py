from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from typing import Any

from ....frep import Capsule, Circle, Node, Polygon, Rect, Tag, Union
from ..errors import ConvertError
from ..lands import NEAR, land_of, merged, sides_of
from ..model import Component, identifier, plain

_NAMES = {"F.Cu": "front", "B.Cu": "back"}


def _tag(pin: str | None, layer: str | None = None, kind: str | None = None) -> Tag:
    return Tag(pin=pin or None, layer=layer, kind=kind)


def _box(x: float, y: float, width: float, height: float, corner: float, turn: float) -> Node:
    """KiCad counts angles against the y axis, the kernel along it."""
    short = min(width, height)
    if corner >= short / 2 - NEAR and abs(width - height) < NEAR:
        return Circle(_round(x), _round(y), _round(width / 2))
    if min(turn % 180, 180 - turn % 180) < 1e-7:
        turn = 0
    elif abs(turn % 180 - 90) < 1e-7:
        turn, width, height = 0, height, width
    return Rect(
        *map(_round, (x, y, width, height)), angle=_round(-turn % 180),
        radius=min(_round(corner), _round(short) / 2),
    )  # fmt: skip


def _round(value: float) -> float:
    return round(value, 6) + 0.0


def fields(part: Component) -> tuple[dict[str, list[Node]], list[Node]]:
    """One shape per pad for each copper layer, and the holes, each tagged with its number."""
    layers: dict[str, list[Node]] = defaultdict(list)
    holes = []
    for pad in part.shape.pads:
        land = land_of(pad)
        if h := land.hole:
            hole = _box(h.x, h.y, h.width, h.height, min(h.width, h.height) / 2, h.angle)
            holes.append(
                replace(hole, tag=_tag(pad.number, None, "plated hole" if pad.plated else "hole"))
            )
        if not land.sides:
            continue
        if pad.polygons:
            loops = merged(land.regions)
            node: Node = Polygon(tuple(tuple((_round(x), _round(y)) for x, y in q) for q in loops))
        else:
            node = _box(pad.x, pad.y, pad.width, pad.height, pad.corner, pad.rotation)
        for side in sorted(land.sides, key="FB".find):
            layers[f"{side}.Cu"].append(replace(node, tag=_tag(pad.number, f"{side}.Cu")))
    return dict(layers), holes


def write_json(part: Component) -> tuple[str, list[str]]:
    layers, holes = fields(part)
    out: dict[str, Any] = {
        "format": "freppy-part",
        "version": 1,
        "name": part.name,
        "units": "mm",
        "y": "down",
        "pins": part.shape.pin_names,
        "layers": {k: Union(tuple(v)).to_dict() for k, v in layers.items()},
        "holes": Union(tuple(holes)).to_dict() if holes else None,
        "courtyard": [list(p) for p in part.shape.courtyard],
    }
    return json.dumps(out, indent=1, ensure_ascii=False) + "\n", _lost(part)


def _lost(part: Component) -> list[str]:
    lost = ["mask and paste openings"] if part.openings else []
    count = sum(not p.drill and not sides_of(p.layers) for p in part.shape.pads)
    if count:
        lost.append(f"{count} mask or paste pads without copper")
    return lost + (["silkscreen lines"] if part.marks else [])


def _num(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _leaf(node: Node) -> str:
    pin = f", tag=Tag(pin={json.dumps(node.tag.pin)})" if node.tag and node.tag.pin else ""
    if isinstance(node, Circle):
        return f"Circle({_num(node.x)}, {_num(node.y)}, radius={_num(node.radius)}{pin})"
    if isinstance(node, Capsule):
        ends = ", ".join(map(_num, (node.x1, node.y1, node.x2, node.y2)))
        return f"Capsule({ends}, width={_num(node.width)}{pin})"
    if isinstance(node, Polygon):
        loops = ", ".join(
            "(" + ", ".join(f"({_num(x)}, {_num(y)})" for x, y in loop) + ")" for loop in node.loops
        )
        return f"Polygon(({loops},){pin})"
    if isinstance(node, Rect):
        size = ", ".join(map(_num, (node.x, node.y, node.width, node.height)))
        angle = f", angle={_num(node.angle)}" if node.angle % 360 else ""
        radius = f", radius={_num(node.radius)}" if node.radius else ""
        return f"Rect({size}{angle}{radius}{pin})"
    raise ConvertError(f"the program has no word for {node.kind}")


def _block(name: str, nodes: list[Node], names: dict[str, str]) -> list[str]:
    rows = [f"{name} = Union(("]
    for node in nodes:
        label = names.get(node.tag.pin or "", "") if node.tag else ""
        rows.append(f"    {_leaf(node)},{'  # ' + plain(label, 40) if label else ''}")
    return [*rows, "))"]


def write_python(part: Component) -> tuple[str, list[str]]:
    layers, holes = fields(part)
    plated = [h for h in holes if h.tag.kind == "plated hole"]
    others = [h for h in holes if h.tag.kind == "hole"]
    used = {type(n).__name__ for n in [*holes, *(x for v in layers.values() for x in v)]}
    used |= {"Union"} | ({"Tag"} if any(n.tag.pin for v in [*layers.values(), holes]
                                         for n in v) else set())  # fmt: skip
    names = part.shape.pin_names
    rows = [f"# {plain(part.name)}: distances in mm, y down, negative inside the copper."]
    rows += [f"from freppy.frep import {', '.join(sorted(used))}", ""]
    known: dict[str, str] = {}
    copper = []
    for layer, nodes in layers.items():
        name = _NAMES.get(layer) or identifier(layer).lower()
        body = "\n".join(_block("", nodes, names))
        if body in known:
            rows += [f"{name} = {known[body]}"]
        else:
            rows += _block(name, nodes, names)
            known[body] = name
        copper.append(f'"{layer}": {name}')
    if plated:
        rows += _block("plated_holes", plated, {})
    if others:
        rows += _block("holes", others, {})
    rows.append(f"copper = {{{', '.join(copper)}}}")
    if names:
        rows.append(f"pins = {json.dumps(names, ensure_ascii=False)}")
    return "\n".join(rows) + "\n", _lost(part)
