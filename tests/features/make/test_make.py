import re

import numpy as np
import pytest
from make_boards import design, one_sided, pad, track, two_sided
from make_judge import RSVG, cut_lines, drawn_cut, kicad_mask, read_png

from freppy.export import write_kicad_pcb
from freppy.features.make import job as jobs
from freppy.features.make import pictures, simulate
from freppy.features.make.board import Frame, Work
from freppy.features.make.job import build, make
from freppy.features.make.paths import steps
from freppy.features.make.raster import components
from freppy.features.make.setup import MACHINES, MODS, Setup, Tool, mods_link, parse_tool
from freppy.frep import from_design
from freppy.ingest import IngestError
from freppy.ingest.kicad_cli import find_kicad_cli

try:
    find_kicad_cli()
    KICAD = bool(RSVG)
except IngestError:
    KICAD = False
outside = pytest.mark.skipif(not KICAD, reason="needs KiCad and rsvg-convert")


def work(d, margin=2.0):
    board = from_design(d)
    return Work(board, Frame.around(board, margin), d.board.thickness)


def text(files, end):
    return next(v for k, v in files.items() if k.endswith(end)).decode()


# Pictures


def test_picture_has_the_polarity_size_and_density_that_mods_reads():
    data = pictures.png(pictures.traces(work(one_sided()), "F.Cu", 1000), 1000)
    pixels, phys = read_png(data)
    assert phys == (39370, 39370, 1)
    assert pixels.shape[:2] == (945, 1339)
    at = lambda x, y: pixels[945 - 1 - int(y / 0.0254), int(x / 0.0254), 0]
    # The pad H1 lies 4 mm right of and 4 mm above machine zero.
    assert at(4, 4) == 255
    assert at(4, 20) == 0


def test_bottom_is_mirrored_and_lies_in_the_same_frame():
    w = work(two_sided())
    top, bottom = (pictures.traces(w, layer, 500) for layer in ("F.Cu", "B.Cu"))
    assert top.shape == bottom.shape
    plain = pictures._cells(
        w, [c.node for c in w.board.copper if "B.Cu" in c.layers], 500, mirrored=False
    )
    assert (bottom[:, ::-1] ^ plain).sum() < 0.002 * plain.size
    assert (bottom ^ plain).sum() > 0.02 * plain.size


def test_holes_are_black_and_the_outline_is_white():
    w = work(two_sided())
    holes, edge = pictures.holes(w, 500), pictures.outline(w, 500)
    assert (~holes).sum() * 0.0508**2 == pytest.approx(np.pi * (3 * 0.25 + 0.16), rel=0.02)
    assert edge.sum() * 0.0508**2 == pytest.approx(600, rel=0.005)
    assert not (edge[0].any() or edge[-1].any() or edge[:, 0].any() or edge[:, -1].any())


@outside
@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_pictures_match_kicad(tmp_path, layer):
    d = two_sided()
    path = tmp_path / "demo.kicad_pcb"
    write_kicad_pcb(d, path)
    w, dpi = work(d), 1000
    ours = pictures.traces(w, layer, dpi)
    high, wide = ours.shape
    step, f = 25.4 / dpi, w.frame
    left = f.x0 + (f.width - wide * step if layer == "B.Cu" else 0)
    theirs = kicad_mask(path, layer, left, f.y0 + f.height - high * step, step, wide, high)
    theirs = theirs[:, ::-1] if layer == "B.Cu" else theirs
    assert theirs.sum() > 10_000
    assert (ours ^ theirs).sum() < 0.002 * theirs.sum()


# Files for machines


@pytest.mark.parametrize("machine", ["grbl", "srm-20"])
def test_units_origin_axes_and_depth_signs(machine):
    """H1 is a 1.5 mm pad centred 4 mm right of and 4 mm above zero: a 0.4 mm tool must run
    around it in a square of 1.5 + 0.4 mm, 0.1016 mm deep, and lift 2 mm between the cuts."""
    _, files = build(
        one_sided(), Setup(machine=machine, tool=Tool(name="t", diameter=0.4), passes=1)
    )
    if machine == "grbl":
        out = text(files, "traces-top.nc")
        assert out.index("G21") < out.index("G1 ")
        assert "G90" in out and "G20" not in out and "G91" not in out
        assert set(re.findall(r"^G0 Z(\S+)", out, re.MULTILINE)) == {"2.000"}
        assert set(re.findall(r"Z(-\S+)", out)) == {"-0.102"}
        assert set(re.findall(r"F(\S+)", out)) == {"150"}
    else:
        out = text(files, "traces-top.rml")
        assert out.startswith("PA;PA;VS4;!VZ4;!PZ0,200;!MC1;")
        assert set(re.findall(r"Z-?\d+,-?\d+,(-?\d+)", out)) == {"-10"}
        assert out.rstrip().endswith("!MC0;PU0,0;")
    around = [np.array(line) for line in cut_lines(out)]
    square = next(p for p in around if (abs(p - 4) < 1.3).all())
    assert square.min(axis=0) == pytest.approx([3.05, 3.05], abs=0.011)
    assert square.max(axis=0) == pytest.approx([4.95, 4.95], abs=0.011)
    # Climb milling: with a clockwise spindle the copper that stays is on the right hand.
    x, y = square.T
    assert (x[:-1] * y[1:] - x[1:] * y[:-1]).sum() < 0


def test_spindle_runs_before_the_first_cut_and_stops_at_the_end():
    _, files = build(two_sided(), Setup(machine="grbl"))
    for name, body in files.items():
        if name.endswith(".nc"):
            out = body.decode()
            assert out.index("M3 S11000") < out.index("G4 P2") < out.index("G1 ")
            assert out.rstrip().endswith("M5\nG0 X0.000 Y0.000\nM30")


def test_plunges_use_their_own_speed():
    _, files = build(two_sided(), Setup(machine="srm-20", feed=4, plunge=1))
    out = text(files, "holes.rml")
    assert "!VZ1;!PZ0,200;" in out
    assert re.search(r"!VZ4;Z\d+,\d+,-22;", out)
    assert re.search(r"!VZ1;Z\d+,\d+,-45;", out)
    _, files = build(two_sided(), Setup(machine="grbl", feed=4, plunge=1))
    assert re.search(r"G1 Z-0.225 F60\nG1 X\S+ Y\S+ F240", text(files, "holes.nc"))


def test_holes_have_their_size_and_go_through():
    d = design(
        [pad("J1", "1", "A", 110, 60, 3, drill=2.0), pad("J1", "2", "B", 120, 60, 2, drill=0.5)]
    )
    made, files = build(d, Setup(machine="grbl", cutter=Tool(name="t", diameter=0.8)))
    out = text(files, "holes.nc")
    (line,) = cut_lines(out)
    assert np.hypot(*(np.array(line) - [12, 12]).T) == pytest.approx(0.6, abs=0.002)
    x, y = np.array(line).T
    assert (x[:-1] * y[1:] - x[1:] * y[:-1]).sum() > 0
    assert min(float(z) for z in re.findall(r"Z(-\S+)", out)) == -1.8
    assert any("0.50 mm" in n for n in made.notes)


def test_slot_is_cut_along_its_axis():
    p = pad("J1", "1", "A", 110, 60, 4, drill=2.0)
    p = p.model_copy(update={"drill_height": 1.0, "rotation": 90})
    _, files = build(design([p]), Setup(machine="grbl", cutter=Tool(name="t", diameter=0.6)))
    points = np.array(cut_lines(text(files, "holes.nc"))[0]) - [12, 12]
    assert np.abs(points).max(axis=0) == pytest.approx([0.2, 0.7], abs=0.003)


def material_left(files, made, end, tool, level):
    moves = simulate.read_gcode(text(files, end))
    step = 0.05
    shape = round(made.size[1] / step), round(made.size[0] / step)
    return ~simulate.removed(moves, tool, step, (step / 2, step / 2), shape, level), step


def test_tabs_hold_the_board_until_they_are_broken():
    setup = Setup(machine="grbl", tabs=4, tab_width=1.5, tab_height=0.5)
    made, files = build(one_sided(), setup)
    high, _ = material_left(files, made, "outline.nc", setup.cut_tool, 1.0)
    low, step = material_left(files, made, "outline.nc", setup.cut_tool, 1.55)
    assert components(high).max() == 2
    assert components(low).max() == 1
    # Closed again with the tabs left out.
    made, files = build(one_sided(), Setup(machine="grbl", tabs=0))
    free, _ = material_left(files, made, "outline.nc", setup.cut_tool, 1.55)
    label = components(free)
    assert label.max() == 2
    middle = label[label.shape[0] // 2, label.shape[1] // 2]
    assert (label == middle).sum() * step**2 == pytest.approx(600, rel=0.01)
    ring = low & ~free
    assert ring.sum() * step**2 / setup.cut_tool.diameter == pytest.approx(4 * 1.5, rel=0.25)


def test_cutouts_keep_their_size():
    hole = [(110.0, 55.0), (116.0, 55.0), (116.0, 58.0), (110.0, 58.0)]
    d = one_sided()
    d.board.outline.append(hole)
    d.board.tracks[:] = [
        t.model_copy(update={"y1": t.y1 + 3, "y2": t.y2 + 3}) for t in d.board.tracks
    ]
    setup = Setup(machine="grbl", tabs=0)
    made, files = build(d, setup)
    left, step = material_left(files, made, "outline.nc", setup.cut_tool, 1.55)
    label = components(left)
    board = label[int(4 / step), int(4 / step)]
    assert (label == board).sum() * step**2 == pytest.approx(600 - 18, rel=0.01)
    first, last = cut_lines(text(files, "outline.nc"))
    assert np.ptp(np.array(first)[:, 0]) < 6 < np.ptp(np.array(last)[:, 0])


def test_order_and_sides():
    made, _ = build(two_sided(), Setup())
    assert [(s.job, s.side) for s in made.shown] == [
        ("traces", "top"), ("holes", "top"), ("outline", "top"), ("traces", "bottom"),
    ]  # fmt: skip
    assert any("Turn the board" in s for s in made.steps)
    assert steps(1.8, 0.6) == pytest.approx([0.6, 1.2, 1.8])


# What the tool can reach


@pytest.mark.parametrize("gap", [0.4, 0.398, 0.6])
def test_a_gap_as_wide_as_the_tool_is_cut(gap):
    made, _ = build(one_sided(gap), Setup())
    (side,) = made.reach
    assert (side.ok, side.total, side.joined) == (3, 3, [])
    assert side.bitten < 0.011


def test_a_gap_that_is_too_narrow_is_named():
    made, _ = build(one_sided(0.3), Setup())
    (side,) = made.reach
    assert [set(g) for g in side.joined] == [{"A", "B"}]
    assert side.places[0].gap == pytest.approx(0.3, abs=0.002)
    assert 105 < side.places[0].x < 125
    assert side.places[0].y == pytest.approx(60.4, abs=0.01)
    assert side.fits == pytest.approx(0.3, abs=0.003)


def test_a_bite_opens_the_gap_and_thins_the_tracks():
    made, _ = build(one_sided(0.3), Setup(bite=0.06))
    (side,) = made.reach
    assert side.joined == []
    assert side.bitten == pytest.approx(0.048, abs=0.015)
    d = one_sided(0.3)
    d.board.tracks[0] = d.board.tracks[0].model_copy(update={"width": 0.5})
    made, _ = build(d, Setup(bite=0.06))
    assert made.reach[0].thin == []
    d.board.tracks[0] = d.board.tracks[0].model_copy(update={"width": 0.42})
    made, _ = build(d, Setup(tool=Tool(name="t", diameter=0.44), bite=0.06))
    (thin,) = made.reach[0].thin
    assert (thin.net, thin.width) == ("A", 0.42)
    assert thin.left == pytest.approx(0.42 - (0.44 - 0.34) / 2, abs=0.003)


def test_deeper_v_bit_cuts_wider():
    tool = Tool(name="v", kind="vbit", diameter=0.1, angle=60)
    assert tool.width(0.1) == pytest.approx(0.1 + 2 * 0.1 * np.tan(np.pi / 6))
    shallow, _ = build(one_sided(0.3), Setup(tool=tool, depth=0.1))
    deep, _ = build(one_sided(0.3), Setup(tool=tool, depth=0.25))
    assert not shallow.reach[0].joined
    assert deep.reach[0].joined


def test_the_simulation_finds_faults_in_a_file():
    d = one_sided()
    setup = Setup(machine="grbl")
    _, files = build(d, setup)
    w = work(d, setup.margin())
    plan = jobs.isolate(w, "F.Cu", setup)
    good = text(files, "traces-top.nc")
    assert jobs.reach(w, plan, setup, good, "gcode").ok == 3
    cuts = good.split("G0 Z2.000\n")
    missing = "G0 Z2.000\n".join([cuts[0], cuts[1].split("G0 X")[0] + cuts[-2], cuts[-1]])
    assert jobs.reach(w, plan, setup, missing, "gcode").joined
    across = good.replace("M5\n", "G0 X10 Y5\nG1 Z-0.1 F100\nG1 X10 Y20\nG0 Z2\nM5\n")
    assert set(jobs.reach(w, plan, setup, across, "gcode").split) == {"A", "B"}
    for bad, why in (
        (good.replace("Z-0.102", "Z-0.302"), "deeper"),
        (good.replace("G0 Z2.000\nG0", "G0 Z-0.1\nG0", 5), "fast"),
        (good.replace("M3 S11000", "M5"), "spindle"),
        (good.replace("G0 X0.000 Y0.000", "G0 X-5 Y0"), "leaves"),
    ):
        with pytest.raises(simulate.BadFile, match=why):
            jobs.reach(w, plan, setup, bad, "gcode")
    with pytest.raises(simulate.BadFile, match="units"):
        jobs.reach(w, plan, setup, good.replace("G21\n", ""), "gcode")


@outside
@pytest.mark.parametrize("machine", ["grbl", "srm-20"])
def test_islands_match_kicad_copper_drawn_by_others(tmp_path, machine):
    d = two_sided()
    path = tmp_path / "demo.kicad_pcb"
    write_kicad_pcb(d, path)
    made, files = build(d, Setup(machine=machine))
    x0, y0, width, height = made.frame
    step = 0.02
    wide, high = int(width / step), int(height / step)
    for r in made.reach:
        out = text(files, f"traces-{r.side}.{'nc' if machine == 'grbl' else 'rml'}")
        cut = drawn_cut(cut_lines(out), r.width, (wide, high), step)[::-1]
        turned = r.side == "bottom"
        left = x0 + (width - wide * step if turned else 0)
        copper = kicad_mask(path, r.layer, left, y0 + height - high * step, step, wide, high)
        copper = copper[:, ::-1] if turned else copper
        label, was, seen, had = components(~cut), components(copper), {}, {}
        for p in d.board.pads:
            if r.layer in p.layers:
                x = p.x - x0
                spot = (
                    int(high - (y0 + height - p.y) / step),
                    int((width - x if turned else x) / step),
                )
                seen.setdefault(p.net, set()).add(int(label[spot]))
                had.setdefault(p.net, set()).add(int(was[spot]))
        assert set(seen) == {"A", "B"}
        assert not seen["A"] & seen["B"]
        assert {n: len(s) for n, s in seen.items()} == {n: len(s) for n, s in had.items()}


# Requests


def test_same_request_is_kept_and_names_are_safe(tmp_path):
    d = one_sided()
    d.name = "../../etc/\x1b[31mpass wd"
    one = make(d, Setup(), tmp_path / "make")
    two = make(d, Setup(), tmp_path / "make")
    assert one == two
    (folder,) = (tmp_path / "make").iterdir()
    assert {p.name for p in folder.iterdir()} >= {f.name for f in one.files}
    assert all(re.fullmatch(r"etc-31mpass-wd-[a-z-]+\.(png|rml)", f.name) for f in one.files)
    assert "\x1b" not in next(folder.glob("*-steps.txt")).read_text()
    # A name cannot end a G-code comment.
    d.name = "x) G0 Z-9 (\nM3"
    _, files = build(d, Setup(machine="grbl"))
    assert "Z-9" not in re.sub(r"\([^()\n]*\)", "", text(files, "traces-top.nc"))


def test_machines_that_only_mods_can_drive_get_pictures():
    made, _files = build(one_sided(), Setup(machine="carvera"))
    assert {f.kind for f in made.files} == {"picture"}
    assert made.reach[0].ok == 3
    assert not made.shown


def test_setup_refuses_nonsense():
    for wrong in (
        {"machine": "x"}, {"tool": "x"}, {"depth": -0.1}, {"feed": 0}, {"bite": 0.2},
        {"cutter": Tool(name="v", kind="vbit", diameter=0.1, angle=30)}, {"passes": 0},
    ):  # fmt: skip
        with pytest.raises(ValueError):
            Setup(**wrong)
    with pytest.raises(ValueError, match="no copper to mill"):
        build(one_sided(), Setup(sides=["B.Cu"]))
    with pytest.raises(ValueError, match="no board"):
        build(design([]).model_copy(update={"board": None}), Setup())
    assert parse_tool("0.3", {}).diameter == 0.3
    assert parse_tool("v30/0.1", {}).angle == 30
    with pytest.raises(ValueError, match="unknown tool"):
        parse_tool("big", {})


def test_mods_links():
    assert mods_link(MACHINES["srm-20"].program) == (
        "https://modsproject.org/?program=programs/machines/Roland/SRM-20+mill/mill+2D+PCB"
    )
    assert mods_link("a b", "https://localhost:8081").startswith(
        "https://localhost:8081/?program=a+b"
    )
    for bad in ("javascript:alert(1)", "file:///etc", "modsproject.org", "https://x/?a=b"):
        with pytest.raises(ValueError):
            mods_link("a", bad)


@pytest.mark.live
def test_every_program_exists_and_reads_pictures():
    import httpx

    for place in MACHINES.values():
        got = httpx.get(MODS + place.program.replace(" ", "%20"))
        assert got.status_code == 200, place.program
        assert "read/png" in got.text, place.program


def test_netless_copper_is_kept_apart():
    d = design(
        [
            pad("J1", "1", None, 110, 60),
            pad("J1", "2", None, 112, 60),
            pad("J2", "1", "A", 114, 60),
        ],
        [track(None, 110, 60, 110, 64), track("A", 114, 60, 118, 64)],
    )
    made, _ = build(d, Setup())
    assert (made.reach[0].total, made.reach[0].ok) == (3, 3)
