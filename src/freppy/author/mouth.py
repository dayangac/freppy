from __future__ import annotations

import re
from typing import Literal

from ..ingest.errors import IngestError
from ..ingest.sexpr import atom, atoms, child, children, numbers, parse
from ..models import Model
from ..parts.kicad import find_footprint

Side = Literal["left", "right", "top", "bottom"]
SIDES: tuple[Side, ...] = ("bottom", "right", "top", "left")
_EDGE_TEXT = re.compile(r"(?:pcb|board)\s*(?:edge|end)|edge\s+of\s+(?:the\s+)?(?:pcb|board)", re.IGNORECASE)
_UP = re.compile(r"vertical(?!.*(?:right|angle))|top.?entry|DF40|mezzanine", re.IGNORECASE)
# In all of these the wires enter at the bottom of the footprint, as their 3D models show.
_SCREWS = re.compile(r"TerminalBlock_Phoenix_.*_Horizontal")
MORE_BODY = 1.0


class Mouth(Model):
    """Where a connector opens, in the footprint's own frame, y down.

    `line` is where the board edge belongs on that side's axis. `side` is None for "upwards".
    """

    side: Side | None
    line: float = 0
    how: str


def _spots(node) -> list[tuple[float, float]]:
    found = [numbers(child(node, k))[:2] for k in ("start", "mid", "end") if child(node, k)]
    if pts := child(node, "pts"):
        found += [numbers(p)[:2] for p in children(pts, "xy")]
    if node[0] == "fp_circle" and len(found) == 1 and (c := child(node, "center")):
        (x, y), (u, v) = numbers(c)[:2], found[0]
        r = ((x - u) ** 2 + (y - v) ** 2) ** 0.5
        found = [(x - r, y - r), (x + r, y + r)]
    return [(p[0], p[1]) for p in found if len(p) == 2]


def _extent(points) -> dict[Side, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return {"left": min(xs), "right": max(xs), "top": min(ys), "bottom": max(ys)}


def _out(side: Side, line: float) -> float:
    return line if side in ("right", "bottom") else -line


def _marked(tree, pads: dict[Side, float]) -> tuple[Side, float] | None:
    """A drawn line beside a note such as "PCB Edge"."""
    notes = [
        numbers(child(t, "at"))[:2] for t in children(tree, "fp_text")
        if len(atoms(t)) > 1 and _EDGE_TEXT.search(atoms(t)[1])
    ]  # fmt: skip
    best = None
    for line in children(tree, "fp_line"):
        spots = _spots(line)
        if atom(line, "layer") not in ("Dwgs.User", "Cmts.User") or len(spots) != 2:
            continue
        (x0, y0), (x1, y1) = spots
        flat, upright = abs(y0 - y1) < 0.01, abs(x0 - x1) < 0.01
        if flat == upright:
            continue
        for x, y in notes:
            away = abs(y - y0) if flat else abs(x - x0)
            along = (x, *sorted((x0, x1))) if flat else (y, *sorted((y0, y1)))
            if away > 3 or not along[1] - 1 <= along[0] <= along[2] + 1:
                continue
            at = y0 if flat else x0
            sides = ("top", "bottom") if flat else ("left", "right")
            side = max(sides, key=lambda s: _out(s, at) - _out(s, pads[s]))
            # Leader arrows are drawn on the same layer and are shorter than the edge itself.
            length = along[2] - along[1]
            if best is None or length > best[0]:
                best = (length, side, at)
    return best and best[1:]


def read_mouth(text: str, name: str) -> Mouth | None:
    """Which way a connector opens, or None if its footprint does not show it."""
    tree = parse(text)
    points, signals = [], []
    for pad in children(tree, "pad"):
        if (at := child(pad, "at")) and (size := child(pad, "size")):
            (x, y), (w, h) = numbers(at)[:2], numbers(size)[:2]
            if len(numbers(at)) > 2 and numbers(at)[2] % 180 == 90:
                w, h = h, w
            corners = [(x - w / 2, y - h / 2), (x + w / 2, y + h / 2)]
            points += corners
            if re.search(r"\d", (atoms(pad) or [""])[0]):
                signals += corners
    if not points:
        return None
    pads = _extent(points)
    if found := _marked(tree, pads):
        return Mouth(side=found[0], line=found[1], how="the board edge drawn in the footprint")
    if _UP.search(name):
        return Mouth(side=None, how="the footprint's name")
    drawn = [
        p for kind in ("fp_line", "fp_poly", "fp_rect", "fp_arc", "fp_circle")
        for item in children(tree, kind) if atom(item, "layer") == "F.Fab"
        for p in _spots(item)
    ]  # fmt: skip
    if not drawn:
        return None
    body = _extent(drawn)
    if _SCREWS.match(name):
        return Mouth(side="bottom", line=body["bottom"], how="how KiCad draws these terminals")
    # Shield and mounting tabs sit near the opening, signal pads away from it.
    pads = _extent(signals or points)
    past = sorted(((_out(s, body[s]) - _out(s, pads[s]), s) for s in SIDES), reverse=True)
    if past[0][0] >= MORE_BODY and past[0][0] - past[1][0] >= MORE_BODY:
        side = past[0][1]
        return Mouth(side=side, line=body[side], how="the body, which reaches past the pads there")
    return None


def find_mouth(source: str) -> Mouth | None:
    library, _, name = source.partition(":")
    path = find_footprint(library, name) if name else None
    if path is None:
        return None
    try:
        return read_mouth(path.read_text(encoding="utf-8", errors="replace"), name)
    except (IngestError, OSError, ValueError, IndexError):
        return None
