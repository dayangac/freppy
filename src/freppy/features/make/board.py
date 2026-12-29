from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

from ...frep import BoardField, meet
from ...frep.view import _Grid, _sample

MAX_CELLS = 40_000_000


@dataclass(frozen=True)
class Frame:
    """The rectangle that every file of a job shares. Machine zero is its lower left corner,
    x to the right and y away from the person. A mirrored side is the board turned over
    around its upright middle line."""

    x0: float
    y0: float
    width: float
    height: float

    @staticmethod
    def around(board: BoardField, margin: float) -> Frame:
        x0, y0, x1, y1 = map(float, (board.outline or board).bounds())
        if board.copper:
            a0, b0, a1, b1 = map(float, BoardField("", (), board.copper).bounds())
            # Kept even, so that the turned board lies in the same place.
            side = max(x0 - a0, a1 - x1, 0.0)
            x0, y0, x1, y1 = x0 - side, min(y0, b0), x1 + side, max(y1, b1)
        return Frame(x0 - margin, y0 - margin, x1 - x0 + 2 * margin, y1 - y0 + 2 * margin)

    def place(self, points: np.ndarray, mirrored: bool) -> np.ndarray:
        """Board coordinates, y down, to machine coordinates, y up."""
        x, y = points[:, 0] - self.x0, self.y0 + self.height - points[:, 1]
        return np.column_stack([self.width - x if mirrored else x, y])

    def back(self, points: np.ndarray, mirrored: bool) -> np.ndarray:
        x = self.width - points[:, 0] if mirrored else points[:, 0]
        return np.column_stack([x + self.x0, self.y0 + self.height - points[:, 1]])


@dataclass(frozen=True)
class Sampled:
    """Distance to the nearest conductor, which one it is, and the distance to any other.
    Row r, column c is the board point (x + c * step, y + r * step)."""

    x: float
    y: float
    step: float
    near: np.ndarray
    who: np.ndarray
    other: np.ndarray


@dataclass(frozen=True)
class Conductors:
    """The copper of one layer as separate conductors: a net, or a piece without a net."""

    layer: str
    leaves: tuple
    owner: tuple[int, ...]
    names: tuple[str, ...]
    tracks: tuple = field(default=())

    @staticmethod
    def of(board: BoardField, layer: str) -> Conductors:
        items = [c for c in board.copper if layer in c.layers]
        groups = list(range(len(items)))

        def join(i: int, j: int) -> None:
            old, new = groups[j], groups[i]
            if old != new:
                groups[:] = [new if g == old else g for g in groups]

        first: dict[str, int] = {}
        for i, item in enumerate(items):
            if item.net:
                join(first.setdefault(item.net, i), i)
        boxes = [c.node.bounds() for c in items]
        loose = [i for i, item in enumerate(items) if not item.net]
        for i, j in itertools.product(loose, range(len(items))):
            a, b = boxes[i], boxes[j]
            apart = a[0] > b[2] or b[0] > a[2] or a[1] > b[3] or b[1] > a[3]
            if i != j and not apart and meet(items[i].node, items[j].node).value <= 0:
                join(j, i)
        order = {g: k for k, g in enumerate(dict.fromkeys(groups))}
        names = [""] * len(order)
        for item, g in zip(items, groups, strict=True):
            k = order[g]
            if item.net and item.net not in names[k].split(" + "):
                names[k] = f"{names[k]} + {item.net}" if names[k] else item.net
        for item, g in zip(items, groups, strict=True):
            names[order[g]] = names[order[g]] or (
                f"{item.ref}.{item.pin} (no net)" if item.pin else "copper without a net"
            )
        leaves, owner = [], []
        for item, g in zip(items, groups, strict=True):
            for leaf in item.node.leaves:
                leaves.append(leaf)
                owner.append(order[g])
        tracks = tuple(c for c in items if c.kind == "track")
        return Conductors(layer, tuple(leaves), tuple(owner), tuple(names), tracks)

    def sample(self, box: tuple[float, float, float, float], step: float) -> Sampled:
        x0, y0, x1, y1 = box
        wide, high = math.ceil((x1 - x0) / step), math.ceil((y1 - y0) / step)
        return Sampled(
            x0, y0, step, *_grid(self.leaves, list(self.owner), x0, y0, step, wide, high)
        )


def _grid(leaves, owner, x, y, step, wide, high, band=None):
    if wide * high > MAX_CELLS:
        raise ValueError(f"{wide} x {high} points is too many; choose a coarser resolution")
    return _sample(_Grid(x, y, step, max(wide, 1), max(high, 1)), leaves, owner, band=band)


def inside(nodes, x: float, y: float, step: float, wide: int, high: int) -> np.ndarray:
    """Which cells have their centre in one of `nodes`; (x, y) is the centre of the first."""
    leaves = [leaf for node in nodes for leaf in node.leaves]
    if not leaves:
        return np.zeros((high, wide), bool)
    return _grid(leaves, [0] * len(leaves), x, y, step, wide, high, band=step)[0] <= 0


@dataclass(frozen=True)
class Work:
    """A board that is to be made, with everything measured from one frame."""

    board: BoardField
    frame: Frame
    thickness: float

    @cached_property
    def sides(self) -> tuple[str, ...]:
        """Outer layers with copper of their own. Pads that only pass through need no milling."""
        outer = list(dict.fromkeys([*self.board.layers[:1], *self.board.layers[-1:]]))
        own = {
            layer
            for c in self.board.copper
            for layer in c.layers
            if layer in outer and (c.kind not in ("pad", "via") or len(c.layers) == 1)
        }
        return tuple(layer for layer in outer if layer in own) or tuple(outer[:1])

    @property
    def single(self) -> bool:
        return len(self.sides) == 1

    def mirrored(self, layer: str) -> bool:
        return layer in ("B.Cu", "bottom")

    @property
    def turned(self) -> bool:
        """Holes and outline are cut from the side that lies on top, the first one milled."""
        return self.mirrored(self.sides[0]) if self.sides else False

    @cached_property
    def conductors(self) -> dict[str, Conductors]:
        return {layer: Conductors.of(self.board, layer) for layer in self.sides}
