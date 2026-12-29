from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*+"|[()]|[^\s()"]+', re.DOTALL)
_ID = re.compile(r'^\((?:uuid|tstamp|id) "?([^")\s]+)"?\)$')
ADDED = {"segment", "via"}


class Changed(ValueError):
    """The result differs from the original in more than was asked for."""


@dataclass
class Kept:
    """What a comparison of two board files found. `items` counts what is the same in both."""

    items: int = 0
    tracks: int = 0
    vias: int = 0
    texts: list[str] = field(default_factory=list)
    refilled: int = 0


def _tree(text: str) -> list:
    """A reader of its own, so that a fault in the patch writer cannot hide itself."""
    root: list = []
    stack = [root]
    for m in _TOKEN.finditer(text):
        token = m[0]
        if token == "(":
            child: list = []
            stack[-1].append(child)
            stack.append(child)
        elif token == ")":
            stack.pop()
            if not stack:
                raise Changed("the file has an unbalanced bracket")
        else:
            stack[-1].append(token)
    if len(stack) != 1 or len(root) != 1:
        raise Changed("the file is damaged")
    return root[0]


def _flat(item) -> str:
    return item if isinstance(item, str) else "(" + " ".join(map(_flat, item)) + ")"


def _is(item, *names: str) -> bool:
    return isinstance(item, list) and bool(item) and item[0] in names


def _own_id(item: list) -> str:
    return next((m[1] for x in item if isinstance(x, list) and (m := _ID.match(_flat(x)))), "")


def _unfilled(zone: list) -> str:
    """A zone without its poured copper, which KiCad computes from everything else."""
    out = []
    for item in zone:
        if _is(item, "filled_polygon", "fill_segments", "filled_segments", "filled_areas_thickness"):
            continue
        if _is(item, "fill"):
            item = [x for x in item if x != "yes"]
        out.append(item)
    return _flat(out)


def _reference(footprint: list) -> list | None:
    for item in footprint:
        if _is(item, "property") and item[1:2] == ['"Reference"']:
            return item
        if _is(item, "fp_text") and item[1:2] == ["reference"]:
            return item
    return None


def _without_place(text: list) -> str:
    return _flat([x for x in text if not _is(x, "at", "effects")])


def compare(original: str, result: str, *, texts: bool = False) -> Kept:
    """Prove that `result` is `original` plus new tracks and vias, or raise Changed.

    Every other item must be there with the same words in the same order. Only the poured copper
    of zones may differ, and with `texts` the place of reference texts.
    """
    old, new = _tree(original), _tree(result)
    known = {_own_id(x) for x in old if isinstance(x, list)} - {""}
    found = Kept()
    at = 0
    for item in new:
        before = old[at] if at < len(old) else None
        if before is not None and item == before:
            at += 1
            found.items += 1
            continue
        if _is(item, *ADDED) and _own_id(item) and _own_id(item) not in known:
            if item[0] == "via":
                found.vias += 1
            else:
                found.tracks += 1
            continue
        if _is(item, "zone") and _is(before, "zone") and _unfilled(item) == _unfilled(before):
            found.refilled += 1
        elif texts and _is(item, "footprint", "module") and _is(before, item[0]):
            _only_reference(before, item)
            found.texts.append((_reference(item) or ["", "", "?"])[2].strip('"'))
        elif _is(item, "footprint", "module") and _zones_only(before, item):
            found.refilled += 1
        else:
            what = item[0] if isinstance(item, list) and item else str(item)
            raise Changed(f"{what} {_own_id(item) if isinstance(item, list) else ''} has changed")
        at += 1
        found.items += 1
    if at != len(old):
        gone = Counter(x[0] if isinstance(x, list) and x else "word" for x in old[at:])
        raise Changed(f"something is missing: {dict(gone)}")
    return found


def _zones_only(before, item: list) -> bool:
    """Whether two footprints differ only in the fill of their own zones."""
    if not _is(before, item[0]) or len(before) != len(item):
        return False
    return all(
        a == b or (_is(a, "zone") and _is(b, "zone") and _unfilled(a) == _unfilled(b))
        for a, b in zip(before, item, strict=True)
    )


def _only_reference(before: list, item: list) -> None:
    a, b = _reference(before), _reference(item)
    if a is None or b is None:
        raise Changed("a part has changed")
    rest_a = [_flat(x) for x in before if x is not a]
    rest_b = [_flat(x) for x in item if x is not b]
    if rest_a != rest_b or _without_place(a) != _without_place(b):
        raise Changed(f"more than the text of {a[2]} has changed")
    size_a, size_b = ([x for x in t if _is(x, "effects")] for t in (a, b))
    if _fonts(size_a) != _fonts(size_b):
        raise Changed(f"the lettering of {a[2]} has changed")


def _fonts(effects: list) -> list[str]:
    return [_flat(x) for e in effects for x in e if not _is(x, "justify")]


def new_items(original: str, result: str) -> dict[str, tuple[str, tuple]]:
    """The added tracks and vias by id, each with its kind and place."""
    known = {_own_id(x) for x in _tree(original) if isinstance(x, list)}
    found = {}
    for item in _tree(result):
        if not _is(item, *ADDED) or (own := _own_id(item)) in known:
            continue
        rows = {x[0]: tuple(map(float, x[1:3])) for x in item if _is(x, "start", "end", "at")}
        if item[0] == "via":
            found[own] = "via", rows["at"]
        else:
            found[own] = "track", (*rows["start"], *rows["end"])
    return found
