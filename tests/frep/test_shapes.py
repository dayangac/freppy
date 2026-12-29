import math
import pickle

import numpy as np
import pytest

from freppy.frep import (
    BoardProgram,
    PlacementError,
    Polygon,
    check_field,
    from_design,
    solve,
    solve_report,
)
from freppy.frep.boxes import Boxes
from freppy.frep.cover import cover

PLUS = [(-1, -3), (1, -3), (1, -1), (3, -1), (3, 1), (1, 1), (1, 3), (-1, 3), (-1, 1), (-3, 1),
        (-3, -1), (-1, -1)]  # fmt: skip
ELL = [(0, 0), (6, 0), (6, 2), (2, 2), (2, 6), (0, 6)]


def ring(radius, count=36):
    return [
        (radius * math.cos(a), radius * math.sin(a))
        for a in np.linspace(0, math.tau, count, endpoint=False)
    ]


def turned(loop, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(c * x - s * y, s * x + c * y) for x, y in loop]


def part(ref, courtyard=(), **kw):
    pad = {"pin": "1", "x": 0.4, "y": 0.4, "width": 0.5, "height": 0.5}
    return {"ref": ref, "pads": [pad], "courtyard": list(courtyard)} | kw


def program(parts, width, height, **kw):
    size = {"width": width, "height": height}
    return BoardProgram.model_validate({"outline": size, "parts": parts} | kw)


@pytest.mark.parametrize("loop", [PLUS, ELL, turned(ELL, 30), [(0, 0), (5, 1), (3, 4), (1, 3)]])
def test_cover_contains_the_shape(loop):
    shape = Polygon((tuple(loop),))
    boxes = Boxes.of(cover(shape))
    x, y = np.random.default_rng(0).uniform(-8, 8, (2, 20000))
    covered = (boxes[:, None].distance(x, y) if len(boxes) > 1 else boxes.distance(x, y)[None]).min(
        axis=0
    ) <= 1e-6
    assert np.all(covered[shape.contains(x, y)])


@pytest.mark.parametrize("loop", [PLUS, ELL, turned(ELL, 30)])
def test_right_angled_cover_is_exact(loop):
    shape = Polygon((tuple(loop),))
    boxes = Boxes.of(cover(shape))
    x, y = np.random.default_rng(0).uniform(-8, 8, (2, 20000))
    extra = (boxes[:, None].distance(x, y).min(axis=0) < -1e-3) & ~shape.contains(x, y)
    assert not extra.any()


def test_round_courtyard_is_one_circle():
    ((*_, a, b, r),) = cover(Polygon((tuple(ring(3)),)))
    assert (a, b) == (0, 0)
    assert r == pytest.approx(3)


def test_interlocking_parts_need_true_shapes():
    # Two L shapes fill a 6 x 8 block only when they nest.
    p = program(
        [part("A", ELL), part("B", ELL)], 8.8, 6.8, spacing=0.1, clearance=0.1, edge_clearance=0.1
    )
    r = solve_report(p)
    assert r.ok, r.violations
    field = from_design(r.design)
    assert {f.rule for f in check_field(field, 0.1, 0.1)} == set()
    boxed = solve_report(p, method="boxes")
    assert not boxed.ok


def test_courtyard_overlap_is_measured_on_the_outline():
    fixed = [
        {"kind": "fixed", "part": "A", "x": 10, "y": 10},
        {"kind": "fixed", "part": "B", "x": 14.5, "y": 14.5},
    ]
    parts = [part("A", ring(3)), part("B", ring(3))]
    assert solve_report(program(parts, 30, 30, constraints=fixed)).ok
    fixed[1]["x"] = fixed[1]["y"] = 14
    (fault,) = solve_report(program(parts, 30, 30, constraints=fixed)).violations
    assert fault.kind == "overlap"
    assert fault.amount == pytest.approx(0.25 + 6 - 4 * math.sqrt(2), abs=0.03)


def test_pad_outside_its_courtyard_still_counts():
    pads = [{"pin": "1", "x": 5, "y": 0, "width": 1, "height": 1}]
    fixed = [
        {"kind": "fixed", "part": "A", "x": 5, "y": 5},
        {"kind": "fixed", "part": "B", "x": 10.5, "y": 5},
    ]
    parts = [part("A", ring(1), pads=pads), part("B", ring(1))]
    r = solve_report(program(parts, 20, 10, constraints=fixed))
    assert [v.kind for v in r.violations][:1] == ["overlap"]


@pytest.mark.parametrize("side", ["top", "bottom"])
def test_pad_polygons_reach_the_design(side):
    tri = [(0, 0), (2, 0), (0, 1)]
    pad = {"pin": "1", "x": 0, "y": 0, "width": 2, "height": 1, "polygons": [tri], "rotation": 90}
    p = program([part("A", pads=[pad])], 12, 12, constraints=[
        {"kind": "fixed", "part": "A", "x": 6, "y": 6}, {"kind": "side", "part": "A", "side": side},
    ])  # fmt: skip
    copper = from_design(solve(p)).pad("A", "1")
    # A quarter turn anticlockwise sends pad +x up the board; the back is flipped top to bottom.
    tip = 4.2 if side == "top" else 7.8
    assert copper.distance(6.02, tip) < 0
    assert copper.distance(6.02, 12 - tip) > 0


def test_seed_argument_overrides_the_program():
    p = program([part("A", PLUS), part("B", ELL), part("C", ring(2))], 20, 20)
    again = p.model_copy(update={"seed": 7})
    assert solve(p, seed=7) == solve(again)
    assert solve(p, seed=7) != solve(p, seed=8)


def test_failure_and_program_survive_pickling():
    p = program([part("A", ring(5))], 6, 6, starts=2)
    assert pickle.loads(pickle.dumps(p)) == p
    with pytest.raises(PlacementError) as e:
        solve(p)
    copy = pickle.loads(pickle.dumps(e.value))
    assert copy.result == e.value.result
    assert str(copy) == str(e.value)


@pytest.mark.parametrize("method", ["boxes", "anneal"])
def test_comparison_methods_solve_an_easy_board(method):
    parts = [part("A", PLUS), part("B", ELL), part("C", ring(2)), part("D")]
    p = program(parts, 24, 24, nets={"N": ["A.1", "D.1"]}, constraints=[
        {"kind": "near", "a": "A", "b": "D", "within": 6},
        {"kind": "fixed", "part": "C", "x": 4, "y": 4},
    ])  # fmt: skip
    r = solve_report(p, method=method, seconds=20)
    assert r.ok, r.violations
    assert {f.rule for f in check_field(from_design(r.design), 0.2, 0.3)} <= {"frep_unconnected"}


def test_crossed_courtyard_is_rejected():
    with pytest.raises(ValueError, match="courtyard"):
        program([part("A", [(0, 0), (3, 3), (3, 0), (0, 3)])], 9, 9)
