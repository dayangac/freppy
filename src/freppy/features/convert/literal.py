from __future__ import annotations

import json
import re
from typing import Any

from .errors import ConvertError

MAX_DEPTH = 40
_SPACE = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.DOTALL)
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_WORD = re.compile(r"[A-Za-z_$][\w$]*")
_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|`(?:[^`\\$]|\\.)*`', re.DOTALL)
_NAMES = {"true": True, "false": False, "null": None, "undefined": None}


def skip(text: str, at: int) -> int:
    return _SPACE.match(text, at).end()


def read(text: str, at: int = 0, depth: int = 0) -> tuple[Any, int]:
    """One JavaScript value written out in full, and where it ends. Code is refused, never run."""
    if depth > MAX_DEPTH:
        raise ConvertError("the file is nested too deeply")
    at = skip(text, at)
    head = text[at : at + 1]
    if head == "{":
        return _object(text, at + 1, depth)
    if head == "[":
        return _array(text, at + 1, depth)
    if found := _STRING.match(text, at):
        return _string(found[0]), found.end()
    if found := _NUMBER.match(text, at):
        return float(found[0]) if re.search(r"[.eE]", found[0]) else int(found[0]), found.end()
    if (found := _WORD.match(text, at)) and found[0] in _NAMES:
        return _NAMES[found[0]], found.end()
    raise ConvertError(f"the file computes a value here, only written out values can be read: "
                       f"{' '.join(text[at : at + 40].split())!r}")  # fmt: skip


def _string(raw: str) -> str:
    body = re.sub(r"\\(['`])", r"\1", raw[1:-1])
    body = re.sub(r'(?<!\\)((?:\\\\)*)"', r'\1\\"', body) if raw[0] != '"' else body
    try:
        return json.loads(f'"{body}"', strict=False)
    except ValueError:
        return body


def _object(text: str, at: int, depth: int) -> tuple[dict, int]:
    out: dict[str, Any] = {}
    while True:
        at = skip(text, at)
        if text[at : at + 1] == "}":
            return out, at + 1
        if found := _STRING.match(text, at):
            key = _string(found[0])
        elif found := _WORD.match(text, at) or _NUMBER.match(text, at):
            key = found[0]
        else:
            raise ConvertError("the file is not a plain object")
        at = skip(text, found.end())
        if text[at : at + 1] != ":":
            raise ConvertError(f"no value for {key[:40]!r}")
        value, at = read(text, at + 1, depth + 1)
        # The same key twice would lose a pad without a word.
        if key in out:
            raise ConvertError(f"{key[:40]!r} is there twice")
        out[key] = value
        at = _comma(text, at, "}")


def _array(text: str, at: int, depth: int) -> tuple[list, int]:
    out: list[Any] = []
    while True:
        at = skip(text, at)
        if text[at : at + 1] == "]":
            return out, at + 1
        value, at = read(text, at, depth + 1)
        out.append(value)
        at = _comma(text, at, "]")


def _comma(text: str, at: int, end: str) -> int:
    at = skip(text, at)
    if text[at : at + 1] == ",":
        return at + 1
    if text[at : at + 1] != end:
        raise ConvertError("the file computes a value, only written out values can be read")
    return at
