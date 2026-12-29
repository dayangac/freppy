import math
import random

import numpy as np
import pytest

from freppy.machine.shapes import Shape, close_pairs, edges_of, inside_outline, segment_distance

F = frozenset(["F.Cu"])


def pour(rng, x, y, size, corners):
    """A polygon with a ragged border, as a filled zone has."""
    turn = [2 * math.pi * k / corners for k in range(corners)]
    return tuple(
        (x + math.cos(t) * r, y + math.sin(t) * r) for t in turn for r in [size * rng.uniform(0.6, 1)]
    )


def slow_pairs(shapes, limit):
    found = []
    for i, a in enumerate(shapes):
        for j, b in list(enumerate(shapes))[i + 1 :]:
            one, two = np.array(edges_of(a.points), float), np.array(edges_of(b.points), float)
            d = segment_distance(np.repeat(one, len(two), 0), np.tile(two, (len(one), 1))).min()
            if any(
                len(s.points) > 2 and inside_outline(e, *t.points[0])[0]
                for s, e, t in ((a, one, b), (b, two, a))
            ):
                d = 0
            if d - a.radius - b.radius < limit:
                found.append((i, j, float(d - a.radius - b.radius)))
    return found


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("limit", [-1e-4, 0.0, 0.3])
def test_close_pairs_with_large_polygons(seed, limit):
    rng = random.Random(seed)
    shapes = [
        Shape("fill", "A", pour(rng, rng.uniform(5, 15), rng.uniform(5, 15), 6, n), 0.0, F)
        for n in (8, 60, 400)
    ]
    for _ in range(80):
        x, y = rng.uniform(0, 20), rng.uniform(0, 20)
        ends = ((x, y), (x + rng.uniform(-2, 2), y + rng.uniform(-2, 2)))
        shapes.append(Shape("track", "A", ends[: rng.choice([1, 2])], rng.choice([0.1, 0.4]), F))
    fast, slow = close_pairs(shapes, limit), slow_pairs(shapes, limit)
    assert [p[:2] for p in fast] == [p[:2] for p in slow] and len(fast) > 20
    assert [p[2] for p in fast] == pytest.approx([p[2] for p in slow])
