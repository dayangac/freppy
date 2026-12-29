from __future__ import annotations

import re
import unicodedata

# Drawing symbols that one PDF reader keeps, another drops and a model may add.
_DROPPED = re.compile("[□◻⬜☐⃞▢■⌀ØøΦφ∅⎕�\ue000-\uf8ff\u200b\u2060\ufeff]")
_SAME = [
    (re.compile(r"\+\s*/\s*[-−–]|[±∓]"), " ± "),
    (re.compile(r"(?<=[\d)\s])[×✕✖╳⨯∗*xX](?=[\s(\d.]|$)"), " x "),
    (re.compile(r"[−–—‐‑]"), "-"),
]
_PIECE = re.compile(r"\d+(?:[.,]\d+)*|\.\d+|[^\W\d_]+|[^\w\s]|_")


def pieces(text: str) -> list[str]:
    """Words, whole numbers and signs of a drawing text, without its symbols and spaces."""
    text = _DROPPED.sub(" ", unicodedata.normalize("NFKC", _DROPPED.sub(" ", text)))
    for pattern, plain in _SAME:
        text = pattern.sub(plain, text)
    return _PIECE.findall(text.casefold())


def printed_on(quote: str, page: str) -> bool:
    """Whether a page holds the quote. Numbers count as a whole: `2.7` is not in `12.7`."""
    want, have = pieces(quote), pieces(page)
    if len("".join(want)) < 3 or not any(p[-1].isdigit() for p in want):
        return False
    size = len(want)
    return any(have[i : i + size] == want for i in range(len(have) - size + 1))
