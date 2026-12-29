from __future__ import annotations

from collections import defaultdict

import numpy as np

from ...machine.shapes import Shape, board_shapes, close_pairs, drawings, fills, ties
from ...models import Design
from .area import Area, Blob, blob

# Shapes that only share an edge touch; rounding in the board file must not make two of them one.
OVERLAP = -1e-4


def _overlap(a: Shape, b: Shape) -> bool:
    """Whether two shapes at distance zero share an area, not only an edge or a corner."""
    for one, other in ((a, b), (b, a)):
        if len(other.points) < 3:
            continue
        edge = Area([blob(other.points)])
        p = Area([blob(one.points)]).rim(0.05) if len(one.points) > 1 else np.array(one.points)
        p = np.vstack([p, np.mean(one.points, axis=0)])
        p = p[edge.distance(p, 0.1) <= 0]
        lines = Area([blob(pair) for pair in zip(other.points, other.points[1:] + other.points[:1], strict=True)])  # fmt: skip
        if len(p) and (lines.distance(p, 1.0) > -OVERLAP).any():
            return True
    return False


def nearly(design: Design, limit: float) -> list[tuple[float, set[str], tuple[float, float]]]:
    """Copper of two nets with less than `limit` mm between, nearest first."""
    shapes = board_shapes(design) + drawings(design) + fills(design.board)
    tied = ties(design)

    def apart(a, b) -> bool:
        if "hole" in (a.kind, b.kind) or a.net == b.net or not (a.net and b.net):
            return False
        if a.ref and a.ref == b.ref and "drawing" in (a.kind, b.kind):
            return False  # A closed solder jumper joins its own pads on purpose.
        one, two = (tied.get((s.ref, s.pin)) for s in (a, b))
        return not (one and one == two)

    found = close_pairs(shapes, limit, apart)
    return sorted(
        ((gap, {shapes[a].net, shapes[b].net}, shapes[a if shapes[a].kind != "fill" else b].at)
         for a, b, gap in found), key=lambda f: f[0],
    )  # fmt: skip


def joined(
    design: Design, text: dict[str, list[Blob]] | None = None
) -> list[tuple[list[str], tuple[float, float]]]:
    """Pieces of copper that hold pads of several nets, found without the net labels of tracks.

    `text`: copper of each layer that only the files have.
    """
    shapes = board_shapes(design) + drawings(design) + fills(design.board)
    shapes += [
        Shape("text", None, tuple(map(tuple, b.points.tolist())), b.radius, frozenset([layer]),
              at=tuple(b.points[0].tolist()))
        for layer, blobs in (text or {}).items() for b in blobs
    ]  # fmt: skip
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    tied = ties(design)
    touching = []
    for a, b, gap in close_pairs(shapes, 1e-6, lambda a, b: "hole" not in (a.kind, b.kind)):
        apart = gap > OVERLAP and shapes[a].net != shapes[b].net
        if apart and (shapes[a].radius or shapes[b].radius or not _overlap(shapes[a], shapes[b])):
            continue
        one, two = (tied.get((shapes[i].ref, shapes[i].pin)) for i in (a, b))
        if one and one == two:
            continue  # A net tie joins two nets on purpose.
        touching.append((a, b))
        parent[find(a)] = find(b)
    nets: dict[int, set[str]] = defaultdict(set)
    for i, shape in enumerate(shapes):
        if shape.kind == "pad" and shape.net:
            nets[find(i)].add(shape.net)
    found = {}
    for a, b in touching:
        root = find(a)
        if len(nets[root]) > 1 and (root not in found or shapes[a].net != shapes[b].net):
            found[root] = shapes[a if shapes[a].kind != "fill" else b].at
    return [(sorted(nets[root]), at) for root, at in sorted(found.items())]
