import numpy as np
import pytest

from freppy.features.make.board import Sampled
from freppy.features.make.raster import components, sweep
from freppy.features.make.trace import close, loops, middles, thin


def area(points):
    """Positive when the loop runs counter-clockwise on a y-up plane."""
    x, y = points[:, 0], -points[:, 1]
    return float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum() / 2)


def discs(*centres, radius=1.0, step=0.02):
    y, x = np.mgrid[-3:3:step, -4:4:step]
    d = np.stack([np.hypot(x - a, y - b) - radius for a, b in centres])
    order = np.sort(d, axis=0)
    other = order[1] if len(centres) > 1 else np.full_like(order[0], np.inf)
    return Sampled(-4, -3, step, order[0], np.argmin(d, axis=0), other)


def test_loop_is_an_offset_circle_with_copper_on_the_right():
    (loop,) = loops(discs((0.3, -0.2)), 0.4)
    assert np.hypot(loop[:, 0] - 0.3, loop[:, 1] + 0.2) == pytest.approx(1.4, abs=2e-4)
    assert area(loop) == pytest.approx(-np.pi * 1.4**2, rel=1e-3)


def test_a_hole_in_copper_runs_the_other_way():
    field = discs((0, 0))
    ring = Sampled(field.x, field.y, field.step, -field.near, field.who, field.other)
    inner = max(loops(ring, 0.3), key=lambda p: -abs(area(p) - np.pi * 0.49))
    assert area(inner) == pytest.approx(np.pi * 0.7**2, rel=2e-3)


def test_middle_line_and_its_room():
    lines = middles(discs((-1.2, 0), (1.2, 0)), 0.0, 0.5)
    points, room = np.vstack([m.points for m in lines]), np.concatenate([m.room for m in lines])
    assert np.abs(points[:, 0]).max() < 1e-3
    assert room == pytest.approx(np.hypot(1.2, points[:, 1]) - 1, abs=1e-3)
    assert room.min() == pytest.approx(0.2, abs=1e-3)
    assert {m.pair for m in lines} == {(0, 1)}


def test_three_conductors_meet_in_one_point():
    lines = middles(discs((-1.5, -1), (1.5, -1), (0, 1.6)), 0.0, 9)
    assert {m.pair for m in lines} == {(0, 1), (0, 2), (1, 2)}


def test_thin_keeps_corners():
    line = np.array([[0, 0], [1, 0.001], [2, 0], [2, 1], [2, 2.0]])
    assert thin(line, 0.01).tolist() == [[0, 0], [2, 0], [2, 2]]
    square = np.array([[0, 0], [1, 0], [1, 1], [0.5, 1], [0, 1.0]])
    assert close(square, 0.01).tolist() == [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]


def brute(mask):
    seen, count = np.zeros(mask.shape, int), 0
    for start in zip(*np.nonzero(mask), strict=True):
        if seen[start]:
            continue
        count += 1
        todo = [start]
        while todo:
            r, c = todo.pop()
            if not (0 <= r < mask.shape[0] and 0 <= c < mask.shape[1]):
                continue
            if mask[r, c] and not seen[r, c]:
                seen[r, c] = count
                todo += [(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)]
    return seen, count


@pytest.mark.parametrize("share", [0.0, 0.3, 0.55, 0.62, 0.8, 1.0])
def test_components_match_a_flood_fill(share):
    mask = np.random.default_rng(3).random((41, 37)) < share
    ours, (seen, count) = components(mask), brute(mask)
    assert (ours > 0).tolist() == mask.tolist()
    assert ours.max() == count
    assert len({*zip(ours[mask].tolist(), seen[mask].tolist(), strict=True)}) == count


def test_sweep_covers_the_width_of_the_tool():
    mask = np.zeros((40, 60), bool)
    sweep(mask, np.array([[0.1, 0.2], [0.4, 0.2]]), np.array([0.05]), 0.01, (0, 0))
    assert mask[:, 25].nonzero()[0].tolist() == list(range(15, 26))
    assert mask[20].nonzero()[0][[0, -1]].tolist() == [5, 45]
