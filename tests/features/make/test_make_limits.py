import re

import pytest
from make_boards import design, one_sided, pad, two_sided

from freppy.features.make import simulate
from freppy.features.make.job import build
from freppy.features.make.setup import CUT_TOOLS, MACHINES, TRACE_TOOLS, Setup, Tool


def thick(mm):
    d = two_sided()
    d.board.thickness = mm
    return d


def flat(diameter, length=None):
    return Tool(name="t", diameter=diameter, length=length)


def lowest(files):
    text = "".join(v.decode() for k, v in files.items() if k.endswith(".nc"))
    return min(float(z) for z in re.findall(r"Z(-[\d.]+)", text))


@pytest.mark.parametrize("mm", [25, 3.3, 0.3, 0, -1.6, float("nan"), float("inf")])
@pytest.mark.parametrize("machine", ["grbl", "srm-20", "carvera"])
def test_an_unusual_thickness_is_not_taken_from_the_file(mm, machine):
    with pytest.raises(ValueError, match=r"thick.*0\.4 to 3\.2 mm.*set the board thickness"):
        build(thick(mm), Setup(machine=machine))


def test_a_thickness_that_the_user_sets_wins_over_the_file():
    _, files = build(thick(25), Setup(machine="grbl", thickness=1.6))
    assert lowest(files) == -1.8
    long = flat(0.8, 6)
    made, files = build(thick(1.6), Setup(machine="grbl", thickness=4, cutter=long))
    assert lowest(files) == -4.2
    assert any("4.00 mm thick" in s for s in made.steps)


def test_a_cut_deeper_than_the_cutter_is_refused():
    with pytest.raises(ValueError, match=r"2\.60 mm deep.*cuts only 2\.36 mm"):
        build(thick(2.4), Setup(machine="grbl"))
    build(thick(2.4), Setup(machine="grbl", cutter="1/16"))
    with pytest.raises(ValueError, match=r"cuts only 0\.60 mm"):
        build(thick(1.6), Setup(machine="grbl", cutter=flat(0.2)))


def test_a_cut_beyond_the_travel_of_the_machine_is_refused():
    deep = Setup(machine="grbl", thickness=18, cutter=flat(6, 30), lift=20, travel=30)
    with pytest.raises(ValueError, match=r"38\.2 mm.*moves only 30\.0 mm"):
        build(thick(1.6), deep)


def test_a_job_larger_than_the_machine_gets_no_paths():
    d = design(
        [pad("J1", "1", "A", 105, 55)], outline=[[(100, 50), (320, 50), (320, 70), (100, 70)]]
    )
    with pytest.raises(ValueError, match=r"203 x 152 mm"):
        build(d, Setup(machine="srm-20"))


@pytest.mark.parametrize(
    ("setting", "allowed"),
    [
        ({"spindle": 0}, "1000 to 60000"), ({"spindle": 90000}, "1000 to 60000"),
        ({"feed": 0}, "0.1 to 7.9"), ({"feed": -2}, "0.1 to 7.9"), ({"feed": 50}, "0.1 to 7.9"),
        ({"plunge": 0.01}, "0.1 to 7.9"), ({"plunge": 20}, "0.1 to 7.9"),
        ({"hole_step": 0.9}, "0.01 to 0.79"), ({"cut_step": 0.9}, "0.01 to 0.79"),
        ({"cut_step": 0}, "0.01 to 0.79"), ({"depth": 0.01}, "0.035 to"), ({"depth": 0.5}, "to 0.396"),
        ({"lift": 0}, "0.5 to 20"), ({"lift": -3}, "0.5 to 20"), ({"below": -1}, "0 to 1"),
        ({"passes": 0}, "1 to 20"), ({"stepover": 2}, "0.1 to 1"), ({"tabs": -1}, "0 to 20"),
        ({"tab_width": 0}, "0.5 to 10"), ({"tab_height": 9}, "0.1 to 3"), ({"bite": 1}, "0 to 0.2"),
        ({"dpi": 5}, "100 to 4000"), ({"thickness": 60}, "0.1 to 20"), ({"travel": 0}, "5 to 500"),
        ({"feed": float("nan")}, "0.1 to 7.9"), ({"lift": float("inf")}, "0.5 to 20"),
    ],
)  # fmt: skip
def test_settings_outside_their_range_are_refused_with_the_range(setting, allowed):
    with pytest.raises(ValueError, match=re.escape(allowed)):
        Setup(machine="grbl", **setting)


def test_the_srm20_takes_no_spindle_speed_from_the_file():
    with pytest.raises(ValueError, match="VPanel"):
        Setup(machine="srm-20", spindle=5000)


def test_steps_and_feeds_follow_the_tool():
    s = Setup(machine="grbl", cutter=flat(0.4, 2))
    assert s.step("holes") == pytest.approx(0.13)
    assert s.step("outline") == pytest.approx(0.308)
    _, files = build(two_sided(), s)
    text = next(v for k, v in files.items() if k.endswith("outline.nc")).decode()
    depths = sorted({float(z) for z in re.findall(r"Z(-[\d.]+)", text)}, reverse=True)
    assert max(a - b for a, b in zip([0, *depths], depths, strict=False)) <= 0.31
    # The starting values of mods: 4 mm/s with 1/64 inch, 2 mm/s with 10 mil.
    assert Setup().speed("feed", TRACE_TOOLS["1/64"]) == 4
    assert Setup().speed("feed", TRACE_TOOLS["10mil"]) == pytest.approx(2)
    assert Setup().step("holes") == 0.254 and Setup().step("outline") == 0.6096


def test_every_starting_value_is_inside_its_own_range():
    for name, place in MACHINES.items():
        for tool in TRACE_TOOLS:
            if (tool == "laser") == (place.kind == "laser"):
                for cutter in CUT_TOOLS:
                    build(one_sided(), Setup(machine=name, tool=tool, cutter=cutter))


def test_a_board_without_tabs_says_that_it_comes_loose():
    made, _ = build(one_sided(), Setup(tabs=0))
    assert any("comes loose" in n for n in made.notes)


def test_the_reader_counts_a_spindle_at_zero_as_standing_still():
    text = "G21\nG17\nG90\nG94\nG54\nG0 Z2\nM3 S0\nG0 X1 Y1\nG1 Z-0.1 F60\nG0 Z2\nM5\nM30\n"
    found = simulate.dangers(simulate.read_gcode(text), (5, 5), 0.1)
    assert found == ["the tool enters the material without the spindle"]


def test_the_reader_finds_cuts_that_are_too_fast():
    text = "G21\nG17\nG90\nG94\nG54\nG0 Z2\nM3 S9000\nG0 X1 Y1\nG1 Z-0.1 F900\nG0 Z2\nM5\nM30\n"
    moves = simulate.read_gcode(text)
    assert simulate.dangers(moves, (5, 5), 0.1, 10) == ["a cut is faster than the tool allows"]
    assert simulate.dangers(moves, (5, 5), 0.1, 15) == []
