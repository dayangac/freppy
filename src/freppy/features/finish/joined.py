from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection

from ...machine.shapes import Shape, board_shapes, close_pairs, drawings, fills, ties
from ...models import Design, Node

Link = tuple[str, Node, Node]
OVERLAP = 1e-4


def joined(shapes: list[Shape], tied: dict | None = None) -> list[int]:
    """The connected piece of each shape, counted as KiCad does."""
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_net = defaultdict(list)
    for i, s in enumerate(shapes):
        if s.net is not None and s.kind != "hole":
            by_net[s.net].append(i)
    for members in by_net.values():
        subset = [shapes[i] for i in members]
        for a, b, d in close_pairs(subset, 1e-6):
            # Copper that touches without any overlap is open for KiCad. Two sharp outlines that
            # cross have the distance zero, though.
            if d < -OVERLAP or not subset[a].radius + subset[b].radius:
                parent[find(members[a])] = find(members[b])
    pads: dict[tuple, int] = {}
    for i, s in enumerate(shapes):
        if s.kind == "pad":
            parent[find(i)] = find(pads.setdefault((s.index, s.layers), i))
            if tied and s.net is not None and (s.ref, s.pin) in tied:
                parent[find(i)] = find(pads.setdefault((*tied[s.ref, s.pin], s.net), i))
    return [find(i) for i in range(len(shapes))]


def open_links(design: Design, nets: Collection[str] | None = None) -> list[Link]:
    """The connections between pads that the board lacks; N separate pieces need N-1."""
    shapes = [
        s for s in board_shapes(design) + drawings(design) + fills(design.board)
        if s.net and s.kind != "hole" and (nets is None or s.net in nets)
    ]  # fmt: skip
    found: dict[str, dict[int, list[Shape]]] = defaultdict(lambda: defaultdict(list))
    for s, g in zip(shapes, joined(shapes, ties(design)), strict=True):
        if s.kind == "pad":
            found[s.net][g].append(s)
    links = []
    for net, pieces in sorted(found.items()):
        done, *waiting = pieces.values()
        while waiting:
            _, a, b, k = min(
                (math.dist(a.at, b.at), i, j, k)
                for k, piece in enumerate(waiting)
                for j, b in enumerate(piece)
                for i, a in enumerate(done)
            )
            one, two = done[a], waiting[k][b]
            links.append((net, Node(ref=one.ref, pin=one.pin), Node(ref=two.ref, pin=two.pin)))
            done = done + waiting.pop(k)
    return links
