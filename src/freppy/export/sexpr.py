from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator

# KiCad counts in 32-bit nanometres.
LIMIT = 2000.0
_TOKEN = re.compile(r'(\()|(\))|"((?:[^"\\]|\\.)*+)"|(\|[^|]*\||[^\s()"]+)', re.DOTALL)
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


class ExportError(ValueError):
    pass


class Raw(str):
    """A bare word; every other string is quoted."""


def _text(value: str) -> str:
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    value = value.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return '"' + re.sub(r"[\x00-\x1f\x7f]", "", value) + '"'


def _number(value: float) -> str:
    if not math.isfinite(value) or abs(value) > LIMIT:
        raise ExportError(f"{value!r} is not a usable board coordinate")
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def dump(node: list, indent: int = 0) -> str:
    out, nested = [], False
    for item in node:
        if isinstance(item, list):
            nested = True
            out.append("\n" + "\t" * (indent + 1) + dump(item, indent + 1))
        elif isinstance(item, Raw):
            out.append(item)
        elif isinstance(item, str):
            out.append(_text(item))
        else:
            out.append(_number(item))
    text = out[0]
    for item in out[1:]:
        text += item if item.startswith("\n") else " " + item
    return f"({text}\n" + "\t" * indent + ")" if nested else f"({text})"


def n(name: str, *items) -> list:
    return [Raw(name), *items]


def points_node(points: Iterable[tuple[float, float]]) -> list:
    return n("pts", *(n("xy", x, y) for x, y in points))


def parse(text: str) -> list:
    """Read a KiCad file so that `dump` writes the same tokens: bare words stay `Raw`."""
    root: list = []
    stack = [root]
    for m in _TOKEN.finditer(text):
        if m[1]:
            child: list = []
            stack[-1].append(child)
            stack.append(child)
        elif m[2]:
            stack.pop()
            if not stack:
                raise ExportError("unbalanced ')' in a KiCad file")
        elif m[4]:
            stack[-1].append(Raw(m[4]))
        else:
            stack[-1].append(_ESCAPE.sub(lambda e: _ESCAPES.get(e[1], e[1]), m[3]))
    if len(stack) != 1 or not root or not isinstance(root[0], list):
        raise ExportError("damaged KiCad file")
    return root[0]


def nodes(tree: list, *names: str) -> Iterator[list]:
    return (i for i in tree if isinstance(i, list) and i and i[0] in names)


def node(tree: list, name: str) -> list | None:
    return next(nodes(tree, name), None)
