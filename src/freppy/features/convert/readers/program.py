from __future__ import annotations

import ast
import json
from typing import Any

from ....frep import Capsule, Circle, Node, Polygon, Rect, Tag, Union, from_dict
from ..errors import ConvertError
from ..lands import Hole, fine_rect, moved
from ..model import Component
from .build import bare_hole, component, holder, pad_from_loops, put_hole

_SHAPES = {"Circle": Circle, "Rect": Rect, "Capsule": Capsule}
Row = tuple[str, list, str, list[str]]


def _box(node: Node) -> tuple[float, float, float, float, float, float]:
    """Centre, size, corner radius and the turn as KiCad counts it."""
    import math

    x, y, u, v, a, b, r = node.box()
    return x, y, 2 * (a + r), 2 * (b + r), r, -math.degrees(math.atan2(v, u)) % 360


def _loops(node: Node) -> list:
    if isinstance(node, Polygon):
        return [list(q) for q in node.loops]
    if node.box() is None:
        raise ConvertError(f"a {node.kind} in the program is not a pad")
    x, y, width, height, corner, angle = _box(node)
    return [moved(fine_rect(width, height, corner), x, y, angle)]


def _key(node: Node) -> str:
    out = node.to_dict()
    out.pop("tag", None)
    return json.dumps(out, sort_keys=True)


def _component(
    name: str, layers: dict[str, Node], holes: list[tuple[Node, bool]], source: str,
    names: dict[str, str], courtyard: list,
) -> Component:  # fmt: skip
    pieces: dict[tuple[str, str], tuple[Node, list[str]]] = {}
    for layer, tree in layers.items():
        counted: dict[tuple[str, str], int] = {}
        for leaf in tree.leaves:
            key = ((leaf.tag and leaf.tag.pin) or "", _key(leaf))
            counted[key] = counted.get(key, 0) + 1
            same = (key[0], f"{key[1]} {counted[key]}")
            pieces.setdefault(same, (leaf, []))[1].append(layer)
    pads = []
    for (pin, _), (leaf, on) in pieces.items():
        if leaf.box() is None:
            pads.append(pad_from_loops(pin, _loops(leaf), on))
            continue
        x, y, width, height, corner, angle = _box(leaf)
        pad = pad_from_loops(pin, [[(0, 0), (1, 0), (1, 1), (0, 1)]], on)
        short = min(width, height)
        pad.x, pad.y, pad.width, pad.height, pad.corner, pad.rotation = (
            x, y, width, height, corner, angle
        )  # fmt: skip
        disc = corner >= short / 2 - 1e-6
        pad.shape = ("circle" if abs(width - height) < 1e-6 else "oval") if disc else (
            "roundrect" if corner > 1e-6 else "rect")  # fmt: skip
        pads.append(pad)
    for node, plated in holes:
        x, y, width, height, _, angle = _box(node)
        pin = (node.tag and node.tag.pin) or ""
        hole = Hole(x, y, width, height, 0 if abs(width - height) < 1e-6 else angle)
        if owner := holder(pads, pin, hole):
            put_hole(owner, hole)
            owner.plated = plated
        else:
            pads.append(bare_hole(hole, pin))
            pads[-1].plated = plated
    return component(name, pads, source, names=names, courtyard=courtyard, openings=False)


def is_json(data: Any) -> bool:
    return isinstance(data, dict) and data.get("format") == "freppy-part"


def convert_json(data: dict, source: str) -> Component:
    try:
        layers = {str(k): from_dict(v) for k, v in data["layers"].items()}
        holes = from_dict(data["holes"]).leaves if data.get("holes") else ()
        names = {str(k): str(v) for k, v in data.get("pins", {}).items()}
        yard = [(float(x), float(y)) for x, y in data.get("courtyard", [])]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise ConvertError(f"the program cannot be read: {e}") from None
    drills = [(h, bool(h.tag) and h.tag.kind == "plated hole") for h in holes]
    return _component(str(data.get("name") or "part"), layers, drills, source, names, yard)


class _Reader:
    """Reads the few calls that a written program holds. The file is never run."""

    def __init__(self) -> None:
        self.names: dict[str, Any] = {}

    def value(self, node: ast.expr) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self.value(node.operand)
        if isinstance(node, (ast.Tuple, ast.List)):
            return tuple(self.value(v) for v in node.elts)
        if isinstance(node, ast.Name) and node.id in self.names:
            return self.names[node.id]
        if isinstance(node, ast.Dict):
            return {
                self.value(k): self.value(v) for k, v in zip(node.keys, node.values, strict=True)
            }
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            args = [self.value(a) for a in node.args]
            words = {k.arg: self.value(k.value) for k in node.keywords}
            kinds = {**_SHAPES, "Union": Union, "Polygon": Polygon, "Tag": Tag}
            if node.func.id in kinds:
                return kinds[node.func.id](*args, **words)
        raise ConvertError(f"line {node.lineno} is more than a part program needs")


def is_python(text: str) -> bool:
    return "from freppy.frep import" in text


def convert_python(name: str, text: str, source: str) -> Component:
    try:
        tree = ast.parse(text)
        reader = _Reader()
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                reader.names[node.targets[0].id] = reader.value(node.value)
    except (SyntaxError, TypeError, ValueError, RecursionError, MemoryError) as e:
        raise ConvertError(f"the program cannot be read: {e}") from None
    layers = reader.names.get("copper")
    if not isinstance(layers, dict) or not all(isinstance(v, Node) for v in layers.values()):
        raise ConvertError("the program has no copper")
    holes = [
        (leaf, plated)
        for key, plated in (("plated_holes", True), ("holes", False))
        if isinstance(reader.names.get(key), Node)
        for leaf in reader.names[key].leaves
    ]
    pins = reader.names.get("pins") or {}
    if not isinstance(pins, dict):
        raise ConvertError("the pins of the program are no list of names")
    names = {str(k): str(v) for k, v in pins.items()}
    return _component(name, layers, holes, source, names, [])
