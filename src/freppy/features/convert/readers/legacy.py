from __future__ import annotations

import ast
import math
import operator
from types import SimpleNamespace
from typing import Any

from ....models import PartShape
from ....parts import convert_legacy as old
from ..errors import ConvertError
from ..lands import Hole, fine_arc
from ..model import Component
from .build import bare_hole, component, holder, pad_from_loops, put_hole

INCH = 25.4
MAX_STEPS = 200_000
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv}  # fmt: skip
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.Gt: operator.gt,
            ast.LtE: operator.le, ast.GtE: operator.ge}  # fmt: skip
_KNOWN = {"zb": -0.06, "zt": 0, "rv": 0.016, "rp": 0.03, "value": ""}
_MATH = {k: getattr(math, k) for k in ("sin", "cos", "tan", "asin", "acos", "sqrt", "pi")}


def _convex(points, z0, z1):
    return [(("loop", [(float(x), float(y)) for x, y in points]), z0, z1)]


def _triangle(x0, y0, x1, y1, x2, y2):
    return [(("loop", [(x0, y0), (x1, y1), (x2, y2)]), 0, 0)]


def _refuse(*_):
    raise ConvertError("the part cuts copper away, which cannot be read")


_CALLS = {**old.SYMBOLIC, "convex": _convex, "triangle": _triangle, "subtract": _refuse,
          "point": lambda x, y, z=0: SimpleNamespace(x=x, y=y, z=z), "range": range, "len": len}  # fmt: skip


class _Self(SimpleNamespace):
    pass


class _Run:
    """Follows the few statements that parts of the old library are made of. Nothing is executed."""

    def __init__(self, names: dict[str, Any]) -> None:
        self.names = dict(names)
        self.steps = 0
        self.at: list[int] = []

    def block(self, body: list[ast.stmt]) -> None:
        for node in body:
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise ConvertError("the part takes too many steps to read")
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                self.assign(node.targets[0], self.value(node.value))
            elif isinstance(node, ast.Expr):
                self.value(node.value)
            elif isinstance(node, ast.If):
                self.block(node.body if self.value(node.test) else node.orelse)
            elif isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                items = self.value(node.iter)
                if len(items) > 10_000:
                    raise ConvertError("the part takes too many steps to read")
                for item in items:
                    self.names[node.target.id] = item
                    self.block(node.body)
            elif not isinstance(node, ast.Pass):
                raise ConvertError(f"line {node.lineno} is more than a part needs")

    def assign(self, target: ast.expr, value: Any) -> None:
        if isinstance(target, ast.Name):
            self.names[target.id] = value
        elif isinstance(target, ast.Attribute) and isinstance(self.value(target.value), _Self):
            setattr(self.names["self"], target.attr, value)
        else:
            raise ConvertError(f"line {target.lineno} is more than a part needs")

    def value(self, node: ast.expr) -> Any:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise ConvertError("the part takes too many steps to read")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)):
            return node.value
        if isinstance(node, ast.Name) and node.id in self.names:
            return self.names[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            a, b = self.value(node.left), self.value(node.right)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                try:
                    return _OPS[type(node.op)](a, b)
                except (ZeroDivisionError, OverflowError):
                    raise ConvertError(f"line {node.lineno} divides by zero") from None
            if isinstance(a, str) and isinstance(b, str) and len(a) + len(b) < 1000:
                return a + b
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            found = self.value(node.operand)
            if isinstance(found, (int, float)):
                return -found
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            a, b = self.value(node.left), self.value(node.comparators[0])
            return _COMPARE[type(node.ops[0])](a, b)
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self.value(v) for v in node.elts]
        if isinstance(node, ast.Subscript):
            items, index = self.value(node.value), self.value(node.slice)
            if (
                isinstance(items, list)
                and isinstance(index, int)
                and -len(items) <= index < len(items)
            ):
                return items[index]
        if isinstance(node, ast.Attribute):
            return self.attribute(node)
        if isinstance(node, ast.Call):
            return self.call(node)
        raise ConvertError(f"line {getattr(node, 'lineno', 0)} is more than a part needs")

    def attribute(self, node: ast.Attribute) -> Any:
        if isinstance(node.value, ast.Name) and node.value.id == "math" and node.attr in _MATH:
            return _MATH[node.attr]
        owner = self.value(node.value)
        if isinstance(owner, SimpleNamespace) and node.attr in vars(owner):
            return vars(owner)[node.attr]
        raise ConvertError(f"line {node.lineno} is more than a part needs")

    def call(self, node: ast.Call) -> Any:
        args = [self.value(a) for a in node.args]
        words = {k.arg: self.value(k.value) for k in node.keywords if k.arg}
        func = node.func
        try:
            if isinstance(func, ast.Name) and func.id in _CALLS and func.id not in self.names:
                return _CALLS[func.id](*args, **words)
            if isinstance(func, ast.Attribute):
                if func.attr == "append" and not words and len(args) == 1:
                    items = self.value(func.value)
                    if isinstance(items, list):
                        items.append(args[0])
                        part = self.names.get("self")
                        if part is not None and items is getattr(part, "pad", None):
                            self.at.append(len(getattr(part, "shape", [])))
                        return None
                if (
                    func.attr == "text"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "self"
                ):
                    x, y, z, *rest = args
                    text = rest[0] if rest else words.get("text", "")
                    return SimpleNamespace(x=x, y=y, z=z, text=str(text))
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id == "math"
                    and func.attr in _MATH
                ):
                    return _MATH[func.attr](*args)
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            raise ConvertError(f"line {node.lineno} cannot be worked out") from None
        raise ConvertError(f"line {node.lineno} calls something a part does not need")


def _classes(text: str) -> tuple[ast.Module, dict[str, ast.ClassDef]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise ConvertError("the file is not Python") from None
    found = {
        n.name: n for n in tree.body
        if isinstance(n, ast.ClassDef)
        and any(isinstance(b, ast.Name) and b.id == "part" for b in n.bases)
    }  # fmt: skip
    return tree, found


def find(text: str) -> list[str]:
    return list(_classes(text)[1])


def _build(tree: ast.Module, node: ast.ClassDef) -> tuple[_Self, list[int]]:
    run = _Run({"self": _Self(), "false": []})
    for item in tree.body:
        # Shared shapes such as `pad_header = cube(...)` stand between the classes.
        if isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name):
            try:
                run.assign(item.targets[0], run.value(item.value))
            except ConvertError:
                continue
    init = next(
        (n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None
    )
    if init is None:
        raise ConvertError(f"{node.name} has no __init__")
    names = [a.arg for a in init.args.args[1:]]
    given = [None] * (len(names) - len(init.args.defaults)) + list(init.args.defaults)
    for name, default in zip(names, given, strict=True):
        if name not in _KNOWN and default is None:
            raise ConvertError(f"{node.name} needs a value for {name}")
        run.names[name] = _KNOWN[name] if name in _KNOWN else run.value(default)
    run.block(init.body)
    return run.names["self"], run.at


def _mm(shape) -> list[tuple[float, float]]:
    kind, *v = shape
    if kind == "rect":
        points = [(v[0], v[1]), (v[2], v[1]), (v[2], v[3]), (v[0], v[3])]
    elif kind == "disc":
        r = v[2] * INCH
        return fine_arc((v[0] * INCH, -v[1] * INCH), r, 0, math.tau)[:-1]
    else:
        points = v[0]
    return [(x * INCH, -y * INCH) for x, y in points]


def _numbered(name: str, item: _Self, at: list[int], source: str) -> Component:
    """A file that lists its pad numbers: the pieces before each `pad.append` are that pad."""
    pads, names, start = [], {}, 0
    labels = {(round(t.x, 9), round(t.y, 9)): t.text for t in getattr(item, "labels", [])}
    for i, stop in enumerate(at):
        pieces = item.shape[start:stop]
        start = stop
        number = str(item.numbers[i + 1])
        z = {round(v, 6) for _, *ends in pieces for v in ends}
        sides = ["*.Cu"] if len(z) > 1 else ["B.Cu"] if max(z) < 0 else ["F.Cu"]
        pads.append(pad_from_loops(number, [_mm(s) for s, *_ in pieces], sides, evenodd=False))
        p = item.pad[i + 1]
        text = labels.get((round(p.x, 9), round(p.y, 9)), "")
        if text and text != number:
            names[number] = text
    holes = getattr(item, "holes", [])
    counts = getattr(item, "drill_pieces", [1] * len(holes))
    cut = 0
    for count, number, plated in (
        zip(counts, item.drilled, item.plated, strict=True) if holes else ()
    ):
        hole = _hole([s for s, *_ in holes[cut : cut + count]])
        cut += count
        owner = holder(pads, number, hole)
        if owner is None:
            pad = bare_hole(hole, str(number))
            pad.plated = bool(plated)
            pads.append(pad)
            continue
        put_hole(owner, hole)
        owner.plated = bool(plated)
    return component(name, pads, source, names=names, openings=False)


def _hole(pieces: list) -> Hole:
    discs = [(x * INCH, -y * INCH, 2 * r * INCH) for kind, x, y, r in
             (p for p in pieces if p[0] == "disc")]  # fmt: skip
    if not discs:
        raise ConvertError("a hole is not round at its ends")
    if len(discs) == 1:
        x, y, d = discs[0]
        return Hole(x, y, d, d)
    (ax, ay, d), (bx, by, _) = min(discs), max(discs)
    angle = -math.degrees(math.atan2(by - ay, bx - ax)) % 180
    return Hole((ax + bx) / 2, (ay + by) / 2, math.dist((ax, ay), (bx, by)) + d, d, angle)


def convert(name: str, text: str, source: str) -> Component:
    tree, found = _classes(text)
    if name not in found:
        raise ConvertError(f"no class {name[:80]!r} in the file")
    item, at = _build(tree, found[name])
    if not isinstance(getattr(item, "shape", None), list) or not isinstance(
        getattr(item, "pad", None), list
    ):
        raise ConvertError(f"{name} has no pads")
    if isinstance(getattr(item, "numbers", None), list) and len(item.numbers) == len(item.pad):
        return _numbered(name, item, at, source)
    try:
        entry = old.convert_item(name, item, item.shape, found[name], text.splitlines(), source)
    except (TypeError, ValueError, IndexError, AttributeError) as e:
        raise ConvertError(f"{name} cannot be read: {e}") from None
    return Component(
        shape=PartShape.model_validate(entry["shape"]), description=entry["description"][:300],
        openings=False,
    )  # fmt: skip


__all__ = ["convert", "find"]
