"""Minimal KiCad s-expression reader that keeps source offsets, so edits leave the rest intact."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.DOTALL)


@dataclass
class Atom:
    text: str
    start: int
    end: int
    quoted: bool = False


@dataclass
class Node:
    start: int
    end: int = 0
    items: list[Node | Atom] = field(default_factory=list)

    @property
    def tag(self) -> str:
        return self.items[0].text if self.items and isinstance(self.items[0], Atom) else ""

    def children(self, *tags: str) -> Iterator[Node]:
        for item in self.items:
            if isinstance(item, Node) and (not tags or item.tag in tags):
                yield item

    def child(self, tag: str) -> Node | None:
        return next(self.children(tag), None)

    def atoms(self) -> list[Atom]:
        return [i for i in self.items if isinstance(i, Atom)]

    def value(self, index: int = 1) -> str:
        atoms = self.atoms()
        return atoms[index].text if len(atoms) > index else ""

    def numbers(self) -> list[float]:
        return [float(a.text) for a in self.atoms()[1:]]

    def walk(self, *tags: str) -> Iterator[Node]:
        for item in self.children():
            if not tags or item.tag in tags:
                yield item
            yield from item.walk(*tags)


def unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), text)


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def parse(text: str) -> Node:
    stack: list[Node] = []
    pos = 0
    while m := _TOKEN.match(text, pos):
        pos = m.end()
        if m[1]:
            stack.append(Node(m.start(1)))
        elif m[2]:
            if not stack:
                raise ValueError("unbalanced parenthesis")
            node = stack.pop()
            node.end = pos
            if not stack:
                return node
            stack[-1].items.append(node)
        elif stack:
            quoted = m[3] is not None
            value = unescape(m[3]) if quoted else m[4]
            start = m.start(3) - 1 if quoted else m.start(4)
            stack[-1].items.append(Atom(value, start, pos, quoted))
        else:
            raise ValueError("text outside the root list")
    raise ValueError("unterminated list")


def edit(text: str, changes: list[tuple[int, int, str]]) -> str:
    """Replace (start, end, new) spans, which must not overlap."""
    out, at = [], 0
    for start, end, new in sorted(changes):
        if start < at:
            raise ValueError("overlapping edits")
        out += [text[at:start], new]
        at = end
    return "".join([*out, text[at:]])
