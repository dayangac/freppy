import math
import re

import numpy as np
import pytest
from make_boards import design, one_sided, pad, two_sided

from freppy.features.make import job as jobs
from freppy.features.make import simulate, uneven
from freppy.features.make.job import build
from freppy.features.make.raster import closest, sweep
from freppy.features.make.setup import Setup, Tool

STANDARD = 0.1016


def side(d, **setup):
    made, files = build(d, Setup(**{"machine": "grbl", **setup}))
    return made.reach[0], made, files


def paths(files):
    return {k: v for k, v in files.items() if not k.endswith("steps.txt")}


def test_a_net_is_only_free_when_the_cut_goes_through_the_copper():
    thick, made, _ = side(one_sided(), depth=0.1, copper=0.1)
    assert thick.ok == 0 and set(thick.joined[0]) >= {"A", "B"}
    assert not made.clean
    assert "not deeper than the copper" in " ".join(thick.level.text)
    with pytest.raises(ValueError, match="trace depth"):
        Setup(copper=0.11)


@pytest.mark.parametrize("tool", ["1/64", "v60", "v40"])
def test_the_lower_number_is_the_depth_less_the_copper(tool):
    r, _, _ = side(one_sided(0.4), tool=tool)
    assert r.ok == 3
    assert r.level.lower.by == pytest.approx(STANDARD - 0.035, abs=0.001)
    assert r.level.lower.what == "through"


def moved(d, setup, off):
    """The same file on a board whose copper lies `off` higher, simulated without the search."""
    _, files = build(d, setup)
    text = next(v for k, v in files.items() if "traces" in k and k.endswith(".nc")).decode()
    work = jobs.Work(
        jobs.from_design(d), jobs.Frame.around(jobs.from_design(d), setup.margin()), 1.6
    )
    plan = jobs.isolate(work, "F.Cu", setup)
    islands, step = jobs.see(work, plan)
    cut = [
        simulate.removed(simulate.read_gcode(text), setup.trace_tool, step, (step / 2, step / 2),
                         islands.mask.shape, level)
        for level in (setup.copper - off, -off)
    ]  # fmt: skip
    return islands.judge(islands.after(cut[0]), islands.after(cut[1]), cut[1])


@pytest.mark.parametrize("tool", ["1/64", "v60", "v40"])
def test_nets_join_just_below_the_lower_number(tool):
    d, setup = one_sided(0.4), Setup(machine="grbl", tool=tool)
    low = side(d, tool=tool)[0].level.lower.by
    assert moved(d, setup, -low + 0.002).ok == 3
    assert moved(d, setup, -low - 0.002).ok == 0


@pytest.mark.parametrize(("width", "angle", "tip"), [(0.5, 40, 0.127), (0.6, 60, 0.1)])
def test_a_v_bit_thins_a_track_from_both_sides(width, angle, tip):
    d = one_sided(0.6)
    d.board.tracks[0] = d.board.tracks[0].model_copy(update={"width": width})
    tool = Tool(name="v", kind="vbit", diameter=tip, angle=angle)
    high = side(d, tool=tool)[0].level.higher
    slope = 2 * math.tan(math.radians(angle / 2))
    thinner = min(width, 0.5) - 0.4
    assert high.what == "thin"
    # The path may lie 0.005 mm off, and the depth in the file is rounded.
    assert high.by == pytest.approx(thinner / slope, abs=0.015)
    assert high.through == pytest.approx(0.5 / slope, abs=0.015)


def test_a_track_that_is_thin_already_counts_until_it_is_cut_through():
    d = one_sided(0.6)
    d.board.tracks = [t.model_copy(update={"width": 0.2}) for t in d.board.tracks]
    r, _, _ = side(d, tool="v60")
    assert len(r.thin) == 4
    high = r.level.higher
    assert high.what == "split" and high.nets[0] in "AB"
    assert high.by == pytest.approx(0.2 / (2 * math.tan(math.pi / 6)), abs=0.015)
    assert 100 < high.x < 130 and 50 < high.y < 70


def test_a_flat_tool_cuts_no_wider_on_a_higher_board():
    r, _, _ = side(one_sided())
    assert r.level.higher.what == "deep"
    assert r.level.higher.by == pytest.approx(0.0156 * 25.4 - STANDARD, abs=0.001)


def test_the_thread_that_stays_first_is_named_with_its_place():
    """A tip much finer than the gap leaves it joined before it leaves the copper."""
    tool = Tool(name="v", kind="vbit", diameter=0, angle=60)
    r, _, _ = side(one_sided(0.4), tool=tool, passes=1)
    low = r.level.lower
    assert low.what == "joined" and 0 < low.by < STANDARD - 0.035
    assert low.nets
    assert 98 < low.x < 132 and 48 < low.y < 72


@pytest.mark.parametrize("shift", [0, 0.004, 0.008, 0.012, 0.016])
def test_a_thread_thinner_than_the_grid_does_not_make_the_number_too_good(shift):
    """Two cuts in one line end 0.03 mm apart, so the thread between them has a known height."""
    step, hole, tool = 0.02, 0.03, Tool(name="v", kind="vbit", diameter=0, angle=40)
    x = (np.arange(100) + 0.5) * step
    near = np.full((100, 100), -1.0)
    near[:, 48:52] = 0.01
    who = np.broadcast_to((x > 1).astype(int), (100, 100)).copy()
    y = 1 + shift
    ways = [(1, -1), (1, y), (1, y), (1, y + hole), (1, y + hole), (1, 3)]
    deep = [-STANDARD, -STANDARD, 1, 1, -STANDARD, -STANDARD]
    points = np.array([(*p, z) for p, z in zip(ways, deep, strict=True)], float)
    cuts = uneven.Cuts(
        simulate.Moves(
            points, points[:-1, 2] > 0, np.ones(len(ways) - 1, bool), np.ones(len(ways) - 1)
        ),
        tool,
        simulate.Copper(near, who, 2, step),
        step,
    )
    slip, _ = uneven.lower(cuts, 0.035)
    true = STANDARD - 0.035 - hole / (2 * math.tan(math.radians(20)))
    assert slip.what == "joined" and true - 0.04 < slip.by <= true + 1e-6


def test_the_expected_unevenness_warns_and_names_a_depth_that_was_simulated():
    calm, made, _ = side(one_sided(), uneven=0.05)
    assert calm.level.warning == ""
    assert side(one_sided())[0].level.warning == ""
    rough, made, files = side(one_sided(), uneven=0.1)
    assert "probe the surface" in rough.level.warning
    assert made.clean
    depth = float(re.search(r"trace depth of ([\d.]+) mm is enough", rough.level.warning)[1])
    assert depth == pytest.approx(0.14)
    again, deeper, _ = side(one_sided(), depth=depth, uneven=0.1)
    flat = [[p[:2] for p in run] for run in made.shown[0].runs]
    assert flat == [[p[:2] for p in run] for run in deeper.shown[0].runs]
    assert again.level.warning == "" and again.ok == 3 and again.width == rough.width
    sheet = next(v for k, v in files.items() if k.endswith("steps.txt")).decode()
    assert "WARNING" in sheet and "do not probe" in sheet


def test_a_deeper_v_bit_says_what_it_costs():
    r, _, _ = side(one_sided(0.6), tool="v40", uneven=0.1)
    assert "mm wide instead of 0.20 mm" in r.level.warning
    tight, _, _ = side(one_sided(0.21), tool="v40", uneven=0.1)
    assert tight.ok == 3
    assert "does not help" in tight.level.warning and "1 of 3 nets" in tight.level.warning


@pytest.mark.parametrize("machine", ["grbl", "srm-20"])
@pytest.mark.parametrize("tool", ["1/64", "v60"])
def test_the_new_settings_leave_every_file_as_it_was(machine, tool):
    plain, kept = (
        paths(build(two_sided(), Setup(machine=machine, tool=tool, **more))[1])
        for more in ({}, {"uneven": 0.3, "copper": 0.05})
    )
    assert plain == kept


def test_lasers_have_no_height_to_check():
    made, files = build(one_sided(), Setup(machine="laser", tool="laser", uneven=1))
    assert made.reach[0].level is None
    assert b"probe" not in next(v for k, v in files.items() if k.endswith("steps.txt"))


def test_closest_agrees_with_sweep():
    rng = np.random.default_rng(4)
    points = rng.uniform(0, 2, (30, 2))
    far = closest((100, 100), points, np.full(29, 0.3), 0.02, (0.01, 0.01))
    for radius in (0.05, 0.13, 0.29):
        mask = np.zeros((100, 100), bool)
        sweep(mask, points, np.full(29, radius), 0.02, (0.01, 0.01))
        assert (mask != (far <= (radius / 0.02) ** 2)).sum() <= 2


def test_a_neck_in_a_pad_is_found_by_the_simulation():
    """Pads and zones are no tracks, only the simulation sees them fall apart."""
    d = design([pad("J1", str(n), "A", 104 + 3 * n, 60, 2) for n in range(3)])
    d.board.pads[1] = d.board.pads[1].model_copy(update={"width": 6, "height": 0.3})
    r, _, _ = side(d, tool="v60")
    assert r.level.higher.what == "split" and r.level.higher.nets == ["A"]
    assert r.level.higher.by < 0.27
