from __future__ import annotations

import re
from dataclasses import dataclass, field

_COMMENT = re.compile(
    r"""//(?:[^\n\\]|\\.|\\\n)*|/\*.*?(?:\*/|\Z)|R"([^\s()\\]{0,16})\(.*?\)\1"|"(?:[^"\\\n]|\\.|\\\n)*"|'(?:[^'\\\n]|\\.)*'""",
    re.DOTALL,
)
_TOKEN = re.compile(
    r"""(?P<str>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')"""
    r"""|(?P<num>0[xX][0-9a-fA-F']+[uUlL]*|0[bB][01']+[uUlL]*|(?:\d[\d']*\.?\d*(?:[eE][+-]?\d+)?|\.\d+)[uUlLfF]*)"""
    r"""|(?P<id>[A-Za-z_]\w*)"""
    r"""|(?P<op><<=|>>=|\.\.\.|->|::|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||[-+*/%&|^]=|[^\s\w])"""
)


@dataclass(frozen=True)
class Token:
    """`only` says on which open condition the token depends."""

    kind: str
    text: str
    file: str
    line: int
    only: str = ""


@dataclass
class Macro:
    name: str
    params: list[str] | None
    body: list[Token]
    file: str
    line: int
    only: str = ""


@dataclass
class Unit:
    """One source file with everything it includes, after the conditions."""

    file: str
    tokens: list[Token] = field(default_factory=list)
    macros: dict[str, list[Macro]] = field(default_factory=dict)
    missing: list[tuple[str, str, int]] = field(default_factory=list)
    includes: set[str] = field(default_factory=set)
    # File and line of a comment that stands behind code, and its words.
    said: dict[tuple[str, int], str] = field(default_factory=dict)


def tokens_of(text: str, file: str, line: int, only: str = "") -> list[Token]:
    return [Token(m.lastgroup or "op", m[0], file, line, only) for m in _TOKEN.finditer(text)]


def lines_of(text: str) -> tuple[list[tuple[int, str]], dict[int, str]]:
    """Logical lines with their first line number, without comments, and the comments."""
    said: dict[int, str] = {}

    def blank(m: re.Match[str]) -> str:
        found = m[0]
        if found[:2] not in {"//", "/*"}:
            if found[0] == "R":
                return '""' + "\n" * found.count("\n")
            return found
        at = text.count("\n", 0, m.start()) + 1
        if "\n" not in found:
            said[at] = f"{said.get(at, '')} {found.strip('/* ')}".strip()[:200]
        return " " + "\n" * found.count("\n")

    clean = _COMMENT.sub(blank, text)
    out, held, start = [], "", 0
    for number, line in enumerate(clean.split("\n"), 1):
        start = start or number
        line = line.rstrip("\r")
        if line.endswith("\\"):
            held += line[:-1] + " "
            continue
        out.append((start, held + line))
        held, start = "", 0
    if held:
        out.append((start, held))
    return out, said
