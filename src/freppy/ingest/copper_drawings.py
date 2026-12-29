from __future__ import annotations

from collections import defaultdict

from freppy.models import Copper, Pad

from .geometry import Point, polygons_within
from .nets import pin_order
from .pad_shapes import pad_loops

Loop = list[Point]
Box = tuple[float, float, float, float]

# Shapes that share an edge count as joined in spite of rounding.
_TOUCH = 1e-5


def _box(loop: Loop) -> Box:
    xs, ys = [p[0] for p in loop], [p[1] for p in loop]
    return min(xs), min(ys), max(xs), max(ys)


def _apart(a: Box, b: Box) -> bool:
    return (
        a[0] > b[2] + _TOUCH or b[0] > a[2] + _TOUCH or a[1] > b[3] + _TOUCH or b[1] > a[3] + _TOUCH
    )


def _joined(drawn: list[Copper], pads: list[Pad], ties: list[list[str]]) -> list[list[str]]:
    # Each entry is one polygon with its layers and, for a pad, its number.
    shapes = [({c.layer}, c.polygon, _box(c.polygon), "") for c in drawn]
    shapes += [
        (set(pad.layers), loop, _box(loop), pad.number) for pad in pads for loop in pad_loops(pad)
    ]
    parent = list(range(len(shapes)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    first: dict[str, int] = {}
    for i, (layers, loop, box, number) in enumerate(shapes):
        if number:
            parent[find(i)] = find(first.setdefault(number, i))
        for j in range(i):
            other_layers, other, other_box, other_number = shapes[j]
            # Pads that overlap without a net tie are a fault, not a connection.
            if number and other_number and not any({number, other_number} <= set(t) for t in ties):
                continue
            if (
                find(i) != find(j)
                and layers & other_layers
                and not _apart(box, other_box)
                and polygons_within(loop, other, _TOUCH)
            ):
                parent[find(i)] = find(j)
    groups: dict[int, list[str]] = defaultdict(list)
    for number, i in first.items():
        groups[find(i)].append(number)
    return sorted((sorted(g, key=pin_order) for g in groups.values() if len(g) > 1), key=_order)


def _order(group: list[str]) -> list:
    return [pin_order(n) for n in group]


def joined_pads(
    copper: list[Copper], pads: list[Pad], ties: dict[str, list[list[str]]]
) -> dict[str, list[list[str]]]:
    """Pad numbers that each footprint connects by its own drawings or overlapping net ties."""
    drawn: dict[str, list[Copper]] = defaultdict(list)
    for item in copper:
        if item.ref:
            drawn[item.ref].append(item)
    numbered: dict[str, list[Pad]] = defaultdict(list)
    for pad in pads:
        if pad.number and any(n.endswith(".Cu") for n in pad.layers):
            numbered[pad.ref].append(pad)
    found = {
        ref: _joined(drawn[ref], own, ties.get(ref, []))
        for ref, own in numbered.items()
        if (ref in drawn or ref in ties) and len({p.number for p in own}) > 1
    }
    return {ref: groups for ref, groups in found.items() if groups}
