from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

from ...models import Board, Pad, Part
from ..bringup.geometry import Point, on_copper, side_of

NEAR = 0.3


@dataclass(frozen=True)
class Grid:
    """The pins of a connector as rows and columns, counted from pin 1.

    `hand` is -1 if, seen from the top of the board with the pins running to the right,
    the second row lies above the first one, and 1 if it lies below.
    """

    at: dict[tuple[int, int], str]
    rows: int
    columns: int
    pitch: float
    start: Point
    along: Point
    hand: int
    side: str
    through: bool

    def number(self, row: int, column: int, way: str) -> str | None:
        """The board pin under one pin of the thing. `way`: straight, turned or mirrored."""
        if way in {"turned", "both"}:
            row, column = self.rows - 1 - row, self.columns - 1 - column
        if way in {"mirrored", "both"}:
            row = self.rows - 1 - row
        return self.at.get((row, column))


def numbered(part: Part) -> list[str]:
    """The pins of a connector without its mounting pads."""
    return sorted({p.number for p in part.pins if p.number.isdigit()}, key=int)


def _axis(pads: dict[str, Pad], angle: float) -> tuple[Point, list[list[str]], float] | None:
    along = (math.cos(angle), math.sin(angle))
    spots: list[tuple[float, list[str]]] = []
    for number, pad in sorted(pads.items(), key=lambda x: x[1].x * along[0] + x[1].y * along[1]):
        t = pad.x * along[0] + pad.y * along[1]
        if spots and t - spots[-1][0] < 0.1:
            spots[-1][1].append(number)
        else:
            spots.append((t, [number]))
    steps = [b[0] - a[0] for a, b in pairwise(spots)]
    counts = {len(s[1]) for s in spots}
    if not steps or max(steps) - min(steps) > 0.1 or len(counts) != 1 or counts.pop() > 2:
        return None
    return along, [s[1] for s in spots], sum(steps) / len(steps)


def grid_of(board: Board | None, part: Part) -> Grid | None:
    """None without a board, or if the pads are not one or two regular rows."""
    pads: dict[str, Pad] = {}
    for pad in board.pads if board else []:
        if pad.ref == part.ref and pad.number.isdigit() and on_copper(pad):
            pads.setdefault(pad.number, pad)
    if len(pads) < 2 or "1" not in pads or set(pads) != set(numbered(part)):
        return None
    first = pads["1"]
    turn = -math.radians(first.rotation)
    near = min(
        (p for n, p in pads.items() if n != "1"),
        key=lambda p: math.dist((p.x, p.y), (first.x, first.y)),
    )
    next_to = math.atan2(near.y - first.y, near.x - first.x)
    angles = [a + b for a in (turn, next_to) for b in (0, math.pi / 2)]
    found = [f for a in angles if (f := _axis(pads, a))]
    if not found:
        return None
    along, columns, pitch = max(found, key=lambda f: len(f[1]))
    if "1" in columns[-1] and "1" not in columns[0]:
        along, columns = (-along[0], -along[1]), columns[::-1]
    if "1" not in columns[0]:
        return None

    def across(number: str) -> float:
        pad = pads[number]
        return (pad.x - first.x) * -along[1] + (pad.y - first.y) * along[0]

    rows, hand = len(columns[0]), 0
    if rows == 2:
        other = across(next(n for n in columns[0] if n != "1"))
        hand = 1 if other > 0 else -1
        columns = [sorted(c, key=lambda n: abs(across(n))) for c in columns]
    at = {(r, c): n for c, column in enumerate(columns) for r, n in enumerate(column)}
    where = side_of(first) or "top"
    side = part.placement.side if part.placement else "top" if where == "both" else where
    return Grid(
        at, rows, len(columns), pitch, (first.x, first.y), along, hand, side, where == "both"
    )


def holes_of(board: Board | None) -> list[tuple[str, Point]]:
    """Mounting holes: a hole of 2 mm or more that belongs to a part without numbered pins."""
    pins: dict[str, set[str]] = defaultdict(set)
    for pad in board.pads if board else []:
        pins[pad.ref].add(pad.number)
    found = {
        pad.ref: (pad.x, pad.y)
        for pad in (board.pads if board else [])
        if pad.drill and pad.drill >= 2 and len(pins[pad.ref] - {""}) <= 1
    }
    return sorted(found.items())


def moved(point: Point, start: Point, along: Point, flip: int = 1) -> Point:
    """A point given from pin 1, with x along the pins and y to their right, on the board."""
    x, y = point[0], point[1] * flip
    return start[0] + x * along[0] - y * along[1], start[1] + x * along[1] + y * along[0]
