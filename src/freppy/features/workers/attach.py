from __future__ import annotations

import re
from pathlib import Path

from ...review.prompts import data
from ...review.worker import CallFailed

# About 80,000 tokens; what a model with a usual context can take besides the task.
ROOM = 240_000
MAX_FILE = 20_000_000
_PAGE = re.compile(r"^===== page (\d+) =====$", re.MULTILINE)
_TELLING = re.compile(
    r"absolute maximum|recommended operating|electrical characteristics|pin (?:functions?|"
    r"descriptions?|configurations?|assignments?)|typical application|must be|required|enable",
    re.IGNORECASE,
)


def _pages(text: str) -> list[tuple[str, str]]:
    marks = list(_PAGE.finditer(text))
    if not marks:
        return [("", text)]
    ends = [m.start() for m in marks[1:]] + [len(text)]
    return [(m[1], text[m.start() : end].rstrip()) for m, end in zip(marks, ends, strict=True)]


def _fit(text: str, room: int) -> tuple[str, list[str]]:
    """The most telling pages that fit, in their order, and the numbers of the others."""
    pages = _pages(text)
    kept, left = set(), room
    order = sorted(range(len(pages)), key=lambda i: (-len(_TELLING.findall(pages[i][1])), i))
    for i in order:
        if len(pages[i][1]) <= left:
            kept.add(i)
            left -= len(pages[i][1]) + 1
    shown = "\n".join(p for i, (_, p) in enumerate(pages) if i in kept)
    return shown, [n or "all" for i, (n, _) in enumerate(pages) if i not in kept]


def with_files(prompt: str, files: list[Path], room: int = ROOM) -> str:
    """The prompt with the text of its files, for a worker whose model has no tools to read them."""
    if not files:
        return prompt
    texts = []
    for path in files:
        if path.suffix.lower() != ".txt" or path.stat().st_size > MAX_FILE:
            raise CallFailed(f"this worker reads only text, not {path.name}")
        texts.append((path.name, path.read_text(encoding="utf-8", errors="replace")))
    left, parts = max(room - len(prompt), 0), []
    shown: dict[str, tuple[str, list[str]]] = {}
    # Short files first, so that what they leave over goes to the long ones.
    for n, (name, text) in enumerate(sorted(texts, key=lambda t: len(t[1]))):
        shown[name] = _fit(text, left // (len(texts) - n))
        left -= len(shown[name][0])
    for name, _ in texts:
        body, missing = shown[name]
        parts.append(data(body, "file", name=name))
        if missing:
            parts.append(f"Left out of {name} for lack of room: pages {', '.join(missing)}.")
    head = "You have no tools to open or search files. This is their text:"
    return "\n\n".join([prompt, head, *parts])
