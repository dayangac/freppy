import math

import numpy as np
import pytest
from pydantic import ValidationError

from freppy.frep import BoardProgram, PlacementError, check_field, from_design, solve, solve_report
from freppy.frep.boxes import Boxes, gap, gap_value
from freppy.frep.solve import _Task


def chip(ref, w=1.0, h=1.2, pitch=1.8, **kw):
    pads = [
        {"pin": p, "x": x, "y": 0, "width": w, "height": h}
        for p, x in (("1", -pitch / 2), ("2", pitch / 2))
    ]
    return {"ref": ref, "pads": pads} | kw


def soic8(ref, **kw):
    pads = [
        {"pin": str(n), "x": x, "y": y * 1.27, "width": 1.5, "height": 0.6}
        for n, x, y in [
            (1, -2.7, -1.5),
            (2, -2.7, -0.5),
            (3, -2.7, 0.5),
            (4, -2.7, 1.5),
            (5, 2.7, 1.5),
            (6, 2.7, 0.5),
            (7, 2.7, -0.5),
            (8, 2.7, -1.5),
        ]
    ]
    return {"ref": ref, "body": (4, 5), "pads": pads} | kw


def header(ref, n=4, **kw):
    pads = [
        {
            "pin": str(i + 1),
            "x": 0,
            "y": i * 2.54,
            "width": 1.7,
            "height": 1.7,
            "shape": "circle",
            "drill": 1.0,
        }
        for i in range(n)
    ]
    return {"ref": ref, "pads": pads} | kw


def program(parts, width=20, height=20, **kw):
    return BoardProgram.model_validate(
        {"outline": {"width": width, "height": height}, "parts": parts} | kw
    )


def mixed(n):
    parts = [
        soic8(f"U{i}") if i % 5 == 0 else header(f"J{i}") if i % 5 == 3 else chip(f"R{i}")
        for i in range(n)
    ]
    pins = [f"{p['ref']}.{q['pin']}" for p in parts for q in p["pads"]]
    np.random.default_rng(n).shuffle(pins)
    nets = {f"N{k}": pins[3 * k : 3 * k + 3] for k in range(len(pins) // 4)}
    return parts, nets


def part_corners(p, design):
    """Body corners worked out from the output alone, without the solver's geometry."""
    pads = [q for q in design.board.pads if q.ref == p.ref]
    out = []
    for q in pads:
        t = math.radians(q.rotation)
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            dx, dy = sx * q.width / 2, sy * q.height / 2
            out.append(
                (
                    q.x + dx * math.cos(t) + dy * math.sin(t),
                    q.y + dy * math.cos(t) - dx * math.sin(t),
                )
            )
    return np.array(out)


def assert_legal(p, design):
    """Right-angled parts only, so bounding boxes are an independent overlap test."""
    boxes = []
    for part in design.parts:
        c = part_corners(part, design)
        lo, hi = c.min(axis=0), c.max(axis=0)
        assert np.all(lo >= p.edge_clearance - 1e-6)
        assert np.all(hi <= np.array([p.outline.width, p.outline.height]) - p.edge_clearance + 1e-6)
        boxes.append((part, lo, hi))
    for i, (a, lo, hi) in enumerate(boxes):
        for b, lo2, hi2 in boxes[i + 1 :]:
            if a.placement.side == b.placement.side:
                assert np.any((lo2 - hi >= p.spacing - 1e-6) | (lo - hi2 >= p.spacing - 1e-6))
    found = check_field(from_design(design), p.clearance, p.edge_clearance)
    assert {f.rule for f in found} <= {"frep_unconnected"}


@pytest.mark.parametrize("n,size", [(2, 11), (5, 16), (10, 21), (20, 29)])
@pytest.mark.parametrize("seed", range(3))
def test_solves_from_2_to_20_parts(n, size, seed):
    parts, nets = mixed(n)
    p = program(parts, size, size, nets=nets, seed=seed, starts=8)
    r = solve_report(p)
    assert r.ok, r.violations
    assert_legal(p, r.design)


def test_same_seed_same_board():
    parts, nets = mixed(5)
    p = program(parts, nets=nets, starts=4)
    assert solve(p) == solve(p)


def pad_at(design, ref, pin):
    return next((q.x, q.y) for q in design.board.pads if (q.ref, q.number) == (ref, pin))


def test_every_constraint_is_met():
    p = program(
        [soic8("U1"), chip("C1"), header("J1"), chip("R1"), chip("R2"), chip("R3"), chip("L1")],
        30,
        25,
        nets={"VCC": ["U1.8", "C1.1", "J1.1"], "GND": ["U1.4", "C1.2", "J1.2"]},
        constraints=[
            {"kind": "near", "a": "C1.1", "b": "U1.8", "within": 3},
            {"kind": "edge", "part": "J1", "edge": "left", "within": 1},
            {"kind": "align", "parts": ["R1", "R2", "R3"], "along": "row"},
            {"kind": "group", "parts": ["R1", "R2", "R3"], "within": 8},
            {"kind": "keep_apart", "a": "L1", "b": "U1", "distance": 6},
            {"kind": "side", "part": "R1", "side": "bottom"},
            {"kind": "fixed", "part": "U1", "x": 15.03, "y": 12.01, "rotation": 90},
        ],
    )
    d = solve(p)
    assert_legal(p, d)
    at = {q.ref: q.placement for q in d.parts}
    assert math.dist(pad_at(d, "C1", "1"), pad_at(d, "U1", "8")) <= 3 + 1e-6
    assert part_corners(d.part("J1"), d)[:, 0].min() <= 1 + 1e-6
    assert at["R1"].y == at["R2"].y == at["R3"].y
    xs = [at[r].x for r in ("R1", "R2", "R3")]
    assert max(xs) - min(xs) <= 8
    assert at["R1"].side == "bottom"
    assert {q.layers[0] for q in d.board.pads if q.ref == "R1"} == {"B.Cu"}
    assert (at["U1"].x, at["U1"].y, at["U1"].rotation) == (15.03, 12.01, 90)
    # Pin 1 starts at the top left; a quarter turn anticlockwise takes it to the bottom left.
    x, y = pad_at(d, "U1", "1")
    assert x < 15.03 and y > 12.01


def test_nets_pull_parts_together():
    parts = [chip("A"), chip("B"), chip("C"), chip("D")]
    tied = solve(program(parts, 60, 60, nets={"N": ["A.2", "B.1"], "M": ["C.2", "D.1"]}))
    assert math.dist(pad_at(tied, "A", "2"), pad_at(tied, "B", "1")) < 5
    assert math.dist(pad_at(tied, "C", "2"), pad_at(tied, "D", "1")) < 5


def test_l_shaped_board_with_cutout():
    p = BoardProgram(
        outline=[(0, 0), (24, 0), (24, 8), (9, 8), (9, 24), (0, 24)],
        cutouts=[[(3, 3), (5, 3), (5, 5), (3, 5)]],
        parts=[soic8("U1"), soic8("U2"), chip("R1"), chip("R2"), chip("R3")],
    )
    d = solve(p)
    field = from_design(d)
    assert {f.rule for f in check_field(field, 0.2, 0.3)} <= {"frep_unconnected"}
    for q in d.parts:
        c = part_corners(q, d)
        assert field.outline.distance(c[:, 0], c[:, 1]).max() <= -0.3 + 1e-6


def test_too_much_for_the_board_is_impossible():
    p = program([soic8(f"U{i}") for i in range(6)], 10, 10)
    with pytest.raises(PlacementError) as e:
        solve(p)
    r = e.value.result
    assert not r.ok
    assert r.note.startswith("Impossible")
    assert r.violations and all(v.message for v in r.violations)


def test_fixed_parts_over_the_edge_or_each_other_do_not_use_up_the_board():
    fixed = [
        {"kind": "fixed", "part": f"J{i}", "x": x, "y": 5, "rotation": 0}
        for i, x in enumerate((0, 0.5, 1))
    ]
    big = [chip(f"J{i}", body=(9, 9)) for i in range(3)]
    p = program([*big, chip("R1")], 14, 10, constraints=fixed)
    r = solve_report(p, seed=1)
    assert r.legal_starts and not r.note.startswith("Impossible")


def test_area_fits_but_shape_does_not():
    p = program([header("J1", 10)], 20, 5, starts=4)
    r = solve_report(p)
    assert not r.ok
    assert "not a proof" in r.note
    assert any(v.kind == "outside" and v.parts == ["J1"] for v in r.violations)


def test_contradiction_names_the_constraint():
    p = program(
        [chip("R1"), chip("R2")],
        constraints=[
            {"kind": "near", "a": "R1", "b": "R2", "within": 3},
            {"kind": "keep_apart", "a": "R1", "b": "R2", "distance": 5},
        ],
        starts=4,
    )
    r = solve_report(p)
    assert not r.ok
    assert {v.constraint for v in r.violations} & {0, 1}
    assert r.violations[0].amount > 0


def test_fixed_parts_that_clash():
    p = program(
        [chip("R1"), chip("R2")],
        constraints=[
            {"kind": "fixed", "part": "R1", "x": 5, "y": 5},
            {"kind": "fixed", "part": "R2", "x": 5.5, "y": 5},
        ],
        starts=2,
    )
    r = solve_report(p)
    assert not r.ok
    assert "Fixed parts" in r.note
    assert r.violations[0].kind == "overlap"


def test_drilled_part_blocks_the_other_side():
    p = program(
        [header("J1"), chip("R1")],
        constraints=[
            {"kind": "fixed", "part": "J1", "x": 10, "y": 5},
            {"kind": "fixed", "part": "R1", "x": 10, "y": 8},
            {"kind": "side", "part": "R1", "side": "bottom"},
        ],
        starts=1,
    )
    assert solve_report(p).violations[0].kind == "overlap"


@pytest.mark.parametrize("seed", range(4))
def test_energy_gradient_matches_finite_difference(seed):
    p = BoardProgram(
        outline=[(0, 0), (14, 0), (14, 8), (9, 8), (9, 14), (0, 14)],
        cutouts=[[(3, 3), (5, 3), (5, 5), (3, 5)]],
        parts=[soic8("U1"), header("J1"), chip("R1"), chip("R2", overhang=True)],
        nets={"A": ["U1.1", "J1.2", "R1.1"], "B": ["U1.5", "R2.2"]},
        constraints=[
            {"kind": "near", "a": "R1.2", "b": "U1.3", "within": 2},
            {"kind": "keep_apart", "a": "R2", "b": "J1", "distance": 4},
            {"kind": "edge", "part": "J1", "edge": "bottom", "within": 0.5},
            {"kind": "edge", "part": "R1", "edge": "right", "within": 0.5},
            {"kind": "group", "parts": ["U1", "R1", "R2"], "within": 5},
            {"kind": "side", "part": "R1", "side": "bottom"},
        ],
    )
    task = _Task(p)
    poses = task.scatter(np.random.default_rng(seed), 20)
    _, grad = task.energy(poses, 0.3, 0.1)
    good = []
    for i in range(poses.shape[1]):
        for k in range(3):
            h = np.zeros(poses.shape[1:])
            h[i, k] = 1e-6
            slope = (
                task.energy(poses + h, 0.3, 0.1)[0] - task.energy(poses - h, 0.3, 0.1)[0]
            ) / 2e-6
            good.append(np.abs(slope - grad[:, i, k]) < 1e-3 * (1 + np.abs(slope)))
    assert np.mean(good) > 0.98


@pytest.mark.parametrize(
    "change",
    [
        {"nets": {"A": ["R9.1"]}},
        {"nets": {"A": ["R1.7"]}},
        {"nets": {"A": ["R1"]}},
        {"nets": {"A": ["R1.1"], "B": ["R1.1"]}},
        {"constraints": [{"kind": "edge", "part": "R9", "edge": "left"}]},
        {"constraints": [{"kind": "teleport", "part": "R1"}]},
        {"constraints": [{"kind": "fixed", "part": "R1", "x": float("nan"), "y": 0}]},
        {"cutouts": [[(30, 30), (31, 30), (31, 31)]]},
        {"cutouts": [[(-1, 3), (5, 3), (5, 5)]]},
        {"outline": [(0, 0), (9, 9), (9, 0), (0, 9)]},
        {"outline": {"width": 0, "height": 3}},
        {"parts": []},
        {"surprise": 1},
    ],
)
def test_bad_programs_are_rejected(change):
    with pytest.raises(ValidationError):
        program(**({"parts": [chip("R1")]} | change))


def test_program_schema_and_json():
    parts, nets = mixed(5)
    p = program(parts, nets=nets)
    assert BoardProgram.model_validate_json(p.model_dump_json()) == p
    assert "constraints" in BoardProgram.model_json_schema()["properties"]


@pytest.mark.parametrize("seed", range(4))
def test_trial_cost_differs_from_the_energy_by_a_constant(seed):
    rng = np.random.default_rng(seed)
    ell = [(-2, -2), (3, -2), (3, 0), (0, 0), (0, 3), (-2, 3)]
    parts = [
        {
            "ref": f"P{i}",
            "pads": [
                {"pin": "1", "x": -0.8, "y": 0.3, "width": 0.8, "height": 0.5, "rotation": 20},
                {"pin": "2", "x": 1.9, "y": -1, "width": 1.2, "height": 1.2, "drill": 0.6 * (i % 2) or None},
            ],
            "courtyard": ell if i % 3 else [],
        }
        for i in range(8)
    ]  # fmt: skip
    program = BoardProgram.model_validate({
        "outline": [(0, 0), (20, 0), (20, 9), (12, 9), (12, 16), (0, 16)],
        "cutouts": [[(4, 4), (7, 4), (7, 6), (4, 6)]],
        "parts": parts,
        "nets": {"A": ["P0.1", "P1.1", "P2.1", "P2.2"], "B": ["P3.1", "P4.2"], "C": ["P5.1"]},
        "constraints": [
            {"kind": "near", "a": "P0.1", "b": "P1", "within": 2},
            {"kind": "group", "parts": ["P1", "P2", "P3"], "within": 4},
            {"kind": "keep_apart", "a": "P0", "b": "P2", "distance": 5},
            {"kind": "align", "parts": ["P3", "P4"], "along": "row"},
            {"kind": "edge", "part": "P5", "edge": "right", "within": 0.5},
            {"kind": "side", "part": "P6", "side": "bottom"},
            {"kind": "fixed", "part": "P7", "x": 15, "y": 4, "rotation": 90},
        ],
    })  # fmt: skip
    for boxes in (False, True):
        task = _Task(program, boxes=boxes)
        pose = task.snap(task.scatter(rng, 1))[0]
        for i in range(7):
            spots = np.column_stack([rng.uniform(-3, 22, (60, 2)), rng.choice([0, 1.5, 2.2], 60)])
            trial = np.repeat(pose[None], len(spots), axis=0)
            trial[:, i] = spots
            whole = task.energy(trial, 0.01)[0]
            assert np.ptp(whole) > 1
            assert np.ptp(whole - task.trial_cost(pose, i, spots, 0.01)) < 1e-9


def test_gap_value_is_the_value_of_gap():
    rng = np.random.default_rng(0)
    rows = rng.uniform(-3, 3, (2, 4000, 7))
    angle = rng.choice([0, math.pi / 2, 0.3, 2.0], (2, 4000))
    rows[..., 2], rows[..., 3] = np.cos(angle), np.sin(angle)
    rows[..., 4:] = np.abs(rows[..., 4:]) * (rng.random((2, 4000, 3)) > 0.2) / 2
    one, two = Boxes.of(rows[0]), Boxes.of(rows[1])
    assert np.abs(gap_value(one, two) - gap(one, two).value).max() < 1e-12
