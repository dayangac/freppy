from __future__ import annotations

from collections import defaultdict

from ...machine.shapes import board_shapes, close_pairs, drawings, fills, ties
from ...models import Design

# Shapes that only share an edge touch; rounding in the board file must not make two of them one.
OVERLAP = -1e-4


def joined(design: Design) -> list[tuple[list[str], tuple[float, float]]]:
    """Pieces of copper that hold pads of several nets, found without the net labels of tracks."""
    shapes = board_shapes(design) + drawings(design) + fills(design.board)
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    tied = ties(design)
    touching = []
    for a, b, gap in close_pairs(shapes, 0.0, lambda a, b: "hole" not in (a.kind, b.kind)):
        if gap > OVERLAP and shapes[a].net != shapes[b].net:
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
