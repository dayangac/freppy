from __future__ import annotations

import re

from ..ingest.errors import IngestError
from ..ingest.sexpr import moved_parts
from .sexpr import ExportError, Raw, dump

_STRING = r'"(?:[^"\\]|\\.)*+"'
_BODY = rf'(?:[^()"]|{_STRING})*+'
for _ in range(5):
    _BODY = rf'(?:[^()"]|{_STRING}|\({_BODY}\))*+'
# Bulky blocks that no patch looks into; as one token each they keep large boards fast.
_BULK = "filled_polygon|fill_segments|filled_segments|render_cache|embedded_files|model|data"
_TOKEN = re.compile(
    rf'\(({_BULK})(?=[\s()]){_BODY}\)|(\()|(\))|{_STRING}|(\|[^|]*\||[^\s()"]+)', re.DOTALL
)
_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t"}
_SPACE = " \t\r\n"


class Span(list):
    """A node that knows where it and each of its items stand in the text."""

    __slots__ = ("end", "spots", "start")

    def __init__(self, start: int) -> None:
        self.start, self.end = start, start
        self.spots: list[tuple[int, int]] = []


def parse_spans(text: str) -> Span:
    root = Span(0)
    stack = [root]
    for m in _TOKEN.finditer(text):
        top = stack[-1]
        kind = m.lastindex
        if kind == 1:
            child = Span(m.start())
            child.end = m.end()
            child.append(Raw(m[1]))
            child.spots.append((m.start() + 1, m.end(1)))
            top.append(child)
            top.spots.append(m.span())
        elif kind == 2:
            stack.append(Span(m.start()))
        elif kind == 3:
            if len(stack) < 2:
                raise ExportError("unbalanced ')' in a KiCad file")
            child = stack.pop()
            child.end = m.end()
            stack[-1].append(child)
            stack[-1].spots.append((child.start, child.end))
        elif kind == 4 and m[4] == "filter_ratio" and top:
            # Some KiCad 9 releases write this entry of pad teardrops without its "(".
            stack.append(Span(m.start()))
            stack[-1].append(Raw(m[4]))
            stack[-1].spots.append(m.span())
        elif kind == 4:
            top.append(Raw(m[4]))
            top.spots.append(m.span())
        else:
            top.append(_ESCAPE.sub(lambda e: _ESCAPES.get(e[1], e[1]), m[0][1:-1]))
            top.spots.append(m.span())
    if len(stack) != 1 or len(root) != 1 or not isinstance(root[0], Span):
        raise ExportError("damaged KiCad file")
    try:
        for part, i, place in moved_parts(root[0]):
            at = Span(part[i].start)
            at.end = part[i].end
            at.extend([Raw("at"), *map(Raw, place)])
            at.spots = [(at.start, at.end)] * len(at)
            part[i] = at
    except IngestError as e:
        raise ExportError(str(e)) from None
    return root[0]


def item_id(node: list) -> str | None:
    """The uuid of an item; KiCad 7 and older call it tstamp, or id in groups."""
    for child in node:
        if isinstance(child, list) and child and child[0] in ("uuid", "tstamp", "id"):
            return str(child[1]) if len(child) > 1 else None
    return None


class Edits:
    """Replacements in a text, given by position and applied together."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.line = "\r\n" if "\r\n" in text else "\n"
        self._found: list[tuple[int, int, str]] = []

    def __bool__(self) -> bool:
        return bool(self._found)

    def replace(self, spot: tuple[int, int], new: str) -> None:
        self._found.append((*spot, new))

    def gap(self, start: int) -> str:
        """The white space before a position."""
        at = start
        while at and self.text[at - 1] in _SPACE:
            at -= 1
        return self.text[at:start]

    def delete(self, spot: tuple[int, int]) -> None:
        self.replace((spot[0] - len(self.gap(spot[0])), spot[1]), "")

    def write(self, node: list, like: Span) -> str:
        """`node` as text, laid out like an item that is in the file already."""
        body = self.text[like.start : like.end]
        if "\n" not in body:
            return re.sub(r"\n\t*", lambda m: " " if m.end() < len(m.string) else "", dump(node))
        gap = self.gap(like.start)
        margin = gap.rpartition("\n")[2] if "\n" in gap else ""
        inner = re.search(r"\n([ \t]*)", body)[1]
        step = inner[len(margin) :] if inner.startswith(margin) and inner != margin else "\t"
        return re.sub(r"\n(\t*)", lambda m: self.line + margin + step * len(m[1]), dump(node))

    def add_after(self, like: Span, node: list) -> None:
        gap = self.gap(like.start)
        gap = gap[gap.rfind(self.line) :] if self.line in gap else gap
        self.replace((like.end, like.end), gap + self.write(node, like))

    def apply(self) -> str:
        out, at = [], 0
        for start, end, new in sorted(self._found, key=lambda e: e[:2]):
            if start < at:
                raise ExportError("two changes touch the same place in the board file")
            out += [self.text[at:start], new]
            at = end
        return "".join([*out, self.text[at:]])
