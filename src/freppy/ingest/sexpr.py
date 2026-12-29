from __future__ import annotations

import math
import re
from collections.abc import Iterator

from .errors import IngestError

Sexpr = list["Sexpr | str"]

# Bulky blocks nobody reads; dropping them in the tokenizer keeps large boards fast.
_SKIP = "filled_segments|render_cache|embedded_files|model"
_STRING = r'"(?:[^"\\]|\\.)*+"'
_BODY = rf'(?:[^()"]|{_STRING})*+'
for _ in range(5):
    _BODY = rf'(?:[^()"]|{_STRING}|\({_BODY}\))*+'

_TOKEN = re.compile(
    rf"\((?:{_SKIP})(?=[\s()]){_BODY}\)|(\(filled_polygon(?=[\s()]){_BODY}\))"
    r'|(\()|(\))|"((?:[^"\\]|\\.)*+)"|([^\s()"]+)',
    re.DOTALL,
)
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}


def parse(text: str) -> Sexpr:
    """Nested lists of strings. A zone fill stays one string, `["filled_polygon", text]`."""
    root: Sexpr = []
    stack: list[Sexpr] = []
    current = root
    for match in _TOKEN.finditer(text):
        kind = match.lastindex
        if kind is None:
            continue
        if kind == 1:
            # Fills are most of a board file, so they are not split into nodes.
            current.append(["filled_polygon", match[1]])
        elif kind == 2:
            child: Sexpr = []
            current.append(child)
            stack.append(current)
            current = child
        elif kind == 3:
            if not stack:
                raise IngestError("Unbalanced ')' in KiCad file")
            current = stack.pop()
        elif kind == 4:
            raw = match[4]
            if "\\" in raw:
                raw = _ESCAPE.sub(lambda m: _ESCAPES.get(m[1], m[1]), raw)
            current.append(raw)
        elif match[5] == "filter_ratio" and current:
            # Some KiCad 9 releases save `(curved_edges no)filter_ratio 0.9)`.
            child = ["filter_ratio"]
            current.append(child)
            stack.append(current)
            current = child
        else:
            current.append(match[5])
    if stack:
        raise IngestError("KiCad file ends early: missing ')'")
    if not root or not isinstance(root[0], list):
        raise IngestError("Not a KiCad s-expression file")
    for part, i, place in moved_parts(root[0]):
        part[i] = ["at", *place]
    return unpacked(root[0])


def unpacked(root: list) -> list:
    """The footprint of a file that KiCad 11 saved, which wraps it in a library of one part."""
    if not root or root[0] != "kicad_footprint_lib":
        return root
    inside = list(children(root, "footprint"))
    if len(inside) != 1:
        raise IngestError(f"the file holds {len(inside)} footprints, not one")
    part = inside[0]
    if child(part, "version") is None:
        part[2:2] = children(root, "version")
    return part


def moved_parts(root: list) -> Iterator[tuple[list, int, list[str]]]:
    """Each part of a KiCad 11 board, which says `transform` where older files say `at`."""
    if not root or root[0] != "kicad_pcb":
        return
    for part in root:
        if not isinstance(part, list) or not part or part[0] != "footprint":
            continue
        for i, item in enumerate(part):
            if isinstance(item, list) and item and item[0] == "transform":
                said = {x[0]: x[1:] for x in item[1:] if isinstance(x, list) and x}
                if any(float(v) != 1 for v in said.get("scale", ())):
                    raise IngestError(f"{part[1]} is a scaled part, which freppy cannot read")
                yield part, i, [*said.get("translate", ["0", "0"]), *said.get("rotate", ["0"])]
                break


def children(node: Sexpr, *names: str) -> Iterator[Sexpr]:
    for item in node:
        if isinstance(item, list) and item and item[0] in names:
            yield item


def child(node: Sexpr, name: str) -> Sexpr | None:
    return next(children(node, name), None)


def atoms(node: Sexpr | None) -> list[str]:
    return [item for item in node[1:] if isinstance(item, str)] if node else []


def atom(node: Sexpr, name: str, default: str = "") -> str:
    values = atoms(child(node, name))
    return values[0] if values else default


def numbers(node: Sexpr | None) -> list[float]:
    found = []
    for value in atoms(node):
        try:
            number = float(value)
        except ValueError:
            continue
        if math.isfinite(number):
            found.append(number)
    return found
