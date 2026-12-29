from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable

import numpy as np

from ...machine.shapes import (
    Shape,
    board_shapes,
    bores,
    close_pairs,
    drawings,
    edge_distances,
    edges_of,
    fills,
    groups,
    outline_edges,
    segment_distance,
    ties,
)
from ...models import Design, Track
from .context import Context, with_planes
from .state import State

Key = tuple[str, int]
ON = 1e-6
# KiCad counts in nanometres and lets nothing pass at the board edge.
EXACT_MM = 5e-7


def _gap(point: tuple[float, float], shape: Shape) -> float:
    """From a point to copper, zero or less on it."""
    rows = np.array(edges_of(shape.points), float)
    own = np.broadcast_to(np.array([*point, *point], float), rows.shape)
    d = float(segment_distance(own, rows).min())
    if len(shape.points) > 2 and d > 0:
        inside = False
        for ax, ay, bx, by in rows.tolist():
            if (ay > point[1]) != (by > point[1]) and point[0] < (bx - ax) * (point[1] - ay) / (by - ay) + ax:
                inside = not inside
        d = 0.0 if inside else d
    return d - shape.radius


class Wiring:
    """Which copper of some nets touches which, to take out branches that lead nowhere."""

    def __init__(self, design: Design, nets: Collection[str]) -> None:
        self.board = design.board
        shapes = [*board_shapes(design), *drawings(design), *fills(with_planes(design).board)]
        self.shapes: list[Shape] = [s for s in shapes if s.net in nets and s.kind != "hole"]
        self.near: dict[int, set[int]] = defaultdict(set)
        for i, j, _ in close_pairs(self.shapes, ON, lambda a, b: a.net == b.net):
            self.near[i].add(j)
            self.near[j].add(i)
        self.where = {(s.kind, s.index): i for i, s in enumerate(self.shapes) if s.kind in ("track", "via")}
        self.gone: set[int] = set()
        self.cut: dict[int, Track] = {}
        self.kept: set[Key] = set()

    def remove(self, keys: Iterable[Key]) -> None:
        """Take these out, and then every branch that has lost its end."""
        todo = [self.where[k] for k in keys if k in self.where]
        while todo:
            i = todo.pop()
            if i in self.gone:
                continue
            self.gone.add(i)
            for j in self.near[i] - self.gone:
                s = self.shapes[j]
                if s.kind in ("track", "via") and (s.kind, s.index) not in self.kept and self.dead(j):
                    todo.append(j)

    def dead(self, i: int) -> bool:
        shape = self.shapes[i]
        others = [self.shapes[j] for j in self.near[i] - self.gone]
        if shape.kind == "via" or len(others) < 2:
            return len(others) < 2
        if len(shape.points) < 2:
            return False
        a, b = shape.points
        at_a = [s for s in others if _gap(a, s) <= shape.radius]
        at_b = [s for s in others if _gap(b, s) <= shape.radius]
        if at_a and at_b:
            return False
        middle = [s for s in others if s not in at_a and s not in at_b]
        if not middle:
            return True
        self._shorten(i, bool(at_a), middle)
        return False

    def _shorten(self, i: int, keep_a: bool, middle: list[Shape]) -> None:
        """Cut a track back to the last branch on it."""
        shape = self.shapes[i]
        a, b = shape.points if keep_a else shape.points[::-1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = dx * dx + dy * dy
        ends = [p for s in middle for p in (s.points if s.kind == "track" else [s.at])]
        spots = []
        for x, y in ends:
            t = min(1.0, max(0.0, ((x - a[0]) * dx + (y - a[1]) * dy) / size))
            if math.hypot(x - a[0] - t * dx, y - a[1] - t * dy) <= shape.radius:
                spots.append((t, (x, y)))
        if not spots or max(spots)[0] >= 1:
            return
        track = self.cut.get(i) or self.board.tracks[shape.index]
        t = max(spots)[0]
        end = round(a[0] + t * dx, 4), round(a[1] + t * dy, 4)
        if math.dist(a, end) < 1e-3:
            return
        old = (track.x1, track.y1) if keep_a else (track.x2, track.y2)
        self.cut[i] = track.model_copy(
            update={"x1": old[0], "y1": old[1], "x2": end[0], "y2": end[1]}
        )

    def result(self, state: State) -> State:
        lost = {(self.shapes[i].kind, self.shapes[i].index) for i in self.gone}
        short = {self.shapes[i].index: t for i, t in self.cut.items() if i not in self.gone}
        if not lost and not short:
            return state
        return state.with_board(
            tracks=[short.get(i, t) for i, t in enumerate(self.board.tracks) if ("track", i) not in lost],
            vias=[v for i, v in enumerate(self.board.vias) if ("via", i) not in lost],
        )


def branches_of(design: Design, refs: Collection[str]) -> tuple[set[Key], set[str]]:
    """Tracks and vias that touch pads of these parts, and the nets of those pads."""
    nets = {p.net for p in design.board.pads if p.ref in refs and p.net}
    shapes = [s for s in board_shapes(design) if s.net in nets and s.kind != "hole"]
    found = set()
    for i, j, _ in close_pairs(
        shapes, ON, lambda a, b: a.net == b.net and (a.ref in refs) != (b.ref in refs)
    ):
        s = shapes[j] if shapes[i].ref in refs else shapes[i]
        if s.kind in ("track", "via"):
            found.add((s.kind, s.index))
    return found, nets


def in_the_way(design: Design, refs: Collection[str], ctx: Context) -> set[Key]:
    """Tracks and vias of other nets that are too near to these parts."""
    shapes = [*board_shapes(design), *drawings(design)]
    holes = [s for s in [*shapes, *bores(design)] if s.kind == "hole" and s.ref in refs]
    wires = [s for s in shapes if s.kind in ("track", "via")]
    if not wires:
        return set()
    found = set()
    for own, limit in (
        ([s for s in shapes if s.ref in refs and s.kind != "hole"], ctx.gap), (holes, ctx.hole_gap),
    ):  # fmt: skip
        both = [*own, *wires]
        n = len(own)
        asked = {} if own is holes else {pad: max(gap, limit) for pad, gap in ctx.gaps.items() if pad[0] in refs}
        for i, j, gap in close_pairs(
            both, max([limit, *asked.values()]) - 1e-4,
            lambda a, b: a.ref in refs and b.ref is None and (a.net is None or a.net != b.net),
        ):
            if j >= n and gap < asked.get((both[i].ref, both[i].pin), limit) - 1e-4:
                found.add((both[j].kind, both[j].index))
    # The hole of a via may be too near to a pad although its ring is not.
    bored = [s for s in bores(design) if s.ref is None]
    pads = [s for s in shapes if s.ref in refs and s.kind == "pad"]
    both = [*pads, *bored]
    for _, j, _ in close_pairs(
        both, ctx.hole_gap - 1e-4,
        lambda a, b: a.kind == "pad" and b.kind == "hole" and (a.net is None or a.net != b.net),
    ):
        found.add(("via", both[j].index))
    return found


def past_edge(design: Design, room: float) -> set[Key]:
    edges = outline_edges(design.board)
    wires = [s for s in board_shapes(design) if s.kind in ("track", "via")]
    if not len(edges) or not wires:
        return set()
    return {
        (s.kind, s.index) for s, d in zip(wires, edge_distances(wires, edges), strict=True)
        if d < room - EXACT_MM
    }  # fmt: skip


def nets_of(design: Design, keys: Iterable[Key]) -> set[str]:
    board = design.board
    items = (board.tracks[i] if kind == "track" else board.vias[i] for kind, i in keys)
    return {item.net for item in items if item.net}


def cut_out(state: State, keys: set[Key]) -> State:
    if not keys:
        return state
    nets = nets_of(state.design, keys)
    wiring = Wiring(state.design, nets)
    wiring.remove(keys)
    done = wiring.result(state)
    bare = {k for k in keys if k not in wiring.where}
    return _drop(done, bare) if bare else done


def _drop(state: State, keys: set[Key]) -> State:
    return state.with_board(
        tracks=[t for i, t in enumerate(state.board.tracks) if ("track", i) not in keys],
        vias=[v for i, v in enumerate(state.board.vias) if ("via", i) not in keys],
    )


def ripped(state: State, nets: Collection[str]) -> State:
    """Without any track or via of these nets, except the vias that only join copper areas."""
    lone = stitches(state.design, nets)
    return state.with_board(
        tracks=[t for t in state.board.tracks if t.net not in nets],
        vias=[v for i, v in enumerate(state.board.vias) if v.net not in nets or i in lone],
    )


def stitches(design: Design, nets: Collection[str]) -> set[int]:
    """Vias that touch no track and no pad."""
    shapes = [s for s in board_shapes(design) if s.net in nets and s.kind != "hole"]
    touched = set()
    for i, j, _ in close_pairs(shapes, ON, lambda a, b: a.net == b.net):
        touched |= {i, j}
    return {s.index for i, s in enumerate(shapes) if s.kind == "via" and i not in touched}


def islands(design: Design, nets: Collection[str]) -> dict[str, list[list[Shape]]]:
    """The separate pieces of copper of each net that hold a pad."""
    shapes = [*board_shapes(design), *drawings(design), *fills(design.board)]
    shapes = [s for s in shapes if s.net in nets and s.kind != "hole"]
    found: dict[str, dict[int, list[Shape]]] = defaultdict(lambda: defaultdict(list))
    for shape, group in zip(shapes, groups(shapes, ties(design)), strict=True):
        found[shape.net][group].append(shape)
    return {
        net: [g for g in by.values() if any(s.kind == "pad" for s in g)] for net, by in found.items()
    }
