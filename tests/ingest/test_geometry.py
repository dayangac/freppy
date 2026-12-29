import math
import random

import pytest

from freppy.ingest.geometry import (
    arc,
    bulge_arc,
    cut_holes,
    join_paths,
    place,
    polygons_within,
    segment_gap,
)


def _inside(point, polygon):
    x, y = point
    hits = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hits = not hits
    return hits


def test_positive_rotation_is_counter_clockwise_with_y_down():
    assert place(1, 0, (10, 10), 90) == (10, 9)


def test_arc_goes_through_its_middle_in_either_direction():
    for mid_y in (1.0, -1.0):
        points = arc((-1, 0), (0, mid_y), (1, 0))
        assert points[0] == (-1, 0) and points[-1] == (1, 0)
        assert all(math.hypot(*p) == pytest.approx(1, abs=1e-5) for p in points)
        assert all(p[1] * mid_y >= 0 for p in points)


def test_straight_arc_is_a_line():
    assert arc((0, 0), (1, 0), (2, 0)) == [(0, 0), (2, 0)]


def test_bulge_of_one_is_a_half_circle():
    points = bulge_arc((0, 0), (2, 0), 1)
    assert min(p[1] for p in points) == pytest.approx(-1, abs=1e-5)


def test_join_paths_handles_reversed_segments_and_sorts_by_area():
    small = [(4, 4), (5, 4), (5, 5), (4, 4)]
    loops = join_paths([small, [(0, 0), (9, 0)], [(9, 9), (9, 0)], [(0, 0), (9, 9)]])
    assert set(loops[0]) == {(0, 0), (9, 0), (9, 9)} and len(loops[0]) == 3
    assert len(loops) == 2


def test_cut_holes_leaves_the_hole_outside():
    ring = cut_holes([(0, 0), (9, 0), (9, 9), (0, 9)], [[(3, 3), (6, 3), (6, 6), (3, 6)]])
    assert _inside((1.1, 4.4), ring) and _inside((8.1, 4.4), ring)
    assert not _inside((4.6, 4.4), ring)


def test_segment_gap():
    square = [(0, 0), (2, 0), (2, 2), (0, 2)]
    assert segment_gap((-1, 1), (3, 1), square) == 0
    assert segment_gap((1, 1), (1.1, 1), square) == 0
    assert segment_gap((3, -5), (3, 5), square) == 1
    assert segment_gap((5, 6), (5, 6), square) == 5


def _slow_within(one, two, limit):
    return any(
        segment_gap(a, b, other) <= limit
        for loop, other in ((one, two), (two, one))
        for a, b in zip(loop, loop[1:] + loop[:1], strict=True)
    )


def test_polygons_within_equals_the_plain_search_over_all_sides():
    rng = random.Random(7)

    def star():
        x, y, size = rng.uniform(0, 8), rng.uniform(0, 8), rng.choice([0.3, 1, 4])
        corners = rng.randint(1, 9)
        turns = sorted(rng.uniform(0, 2 * math.pi) for _ in range(corners))
        far = [size * rng.uniform(0.4, 1) for _ in turns]
        pairs = zip(turns, far, strict=True)
        return [(x + r * math.cos(t), y + r * math.sin(t)) for t, r in pairs]

    seen = set()
    for _ in range(3000):
        one, two, limit = star(), star(), rng.choice([0, 1e-5, 0.5])
        expected = _slow_within(one, two, limit)
        assert polygons_within(one, two, limit) == expected
        seen.add(expected)
    assert seen == {True, False}
    assert not polygons_within([], [(0, 0), (1, 0), (0, 1)], 1)
