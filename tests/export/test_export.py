from __future__ import annotations

import json
import math
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from freppy.export import ExportError, fill_zones, write_kicad_pcb
from freppy.ingest import kicad_environment, load, run_kicad_cli
from freppy.ingest.kicad_board import read_board
from freppy.ingest.kicad_cli import major
from freppy.models import (
    Board,
    Design,
    Machine,
    Net,
    Pad,
    Part,
    PartShape,
    Pin,
    Placement,
    Track,
    Via,
    Zone,
)
from freppy.models import Node as Pinned
from freppy.parts import load_part
from freppy.parts.kicad import find_footprint
from freppy.parts.outline import turn

KICAD_CLI = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
kicad = pytest.mark.skipif(not KICAD_CLI.is_file(), reason="KiCad is not installed")
SMD = ["F.Cu", "F.Mask", "F.Paste"]


def place(shape: PartShape, ref: str, at: Placement, nets: dict[str, str]) -> list[Pad]:
    flip = {"F": "B", "B": "F"}
    out = []
    for p in shape.pads:
        p = p.model_copy(deep=True)
        if at.side == "bottom":
            p.y, p.rotation = -p.y, -p.rotation
            p.polygons = [[(x, -y) for x, y in loop] for loop in p.polygons]
            p.drill_offset = (p.drill_offset[0], -p.drill_offset[1])
            p.layers = [flip[n[0]] + n[1:] if n[1] == "." and n[0] in flip else n for n in p.layers]
        dx, dy = turn(p.x, p.y, at.rotation)
        p.x, p.y = round(at.x + dx, 6), round(at.y + dy, 6)
        p.ref, p.net = ref, nets.get(p.number)
        p.rotation = (p.rotation + at.rotation) % 360
        out.append(p)
    return out


def two_pads(name: str, corner: float = 0.0) -> PartShape:
    pads = [
        Pad(ref="", number=str(n), x=x, y=0, width=1, height=1, layers=SMD, corner=corner,
            shape="roundrect" if corner else "rect")
        for n, x in ((1, -1.0), (2, 1.0))
    ]  # fmt: skip
    return PartShape(name=name, pads=pads, source="test")


def design() -> Design:
    top = Placement(x=10, y=10)
    back = Placement(x=20, y=10, rotation=90, side="bottom")
    pads = place(two_pads("a", 0.25), "R1", top, {"1": "GND", "2": 'S"1\\'})
    pads += place(two_pads("b"), "R2", back, {"1": 'S"1\\', "2": "GND"})
    s = {(p.ref, p.number): p for p in pads}
    a, b = s["R1", "2"], s["R2", "1"]
    signal = 'S"1\\'
    parts = [
        Part(ref="R1", value="10k", placement=top, pins=[Pin(number="1", name="A", etype="passive")]),
        Part(ref="R2", value="1k", placement=back, dnp=True),
    ]
    nets = [
        Net(name="GND", nodes=[Pinned(ref="R1", pin="1"), Pinned(ref="R2", pin="2")]),
        Net(name=signal, nodes=[Pinned(ref="R1", pin="2"), Pinned(ref="R2", pin="1")]),
    ]
    square = [(0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (0.0, 20.0)]
    inner = [(1.0, 1.0), (29.0, 1.0), (29.0, 19.0), (1.0, 19.0)]
    board = Board(
        outline=[square],
        layers=["F.Cu", "B.Cu"],
        pads=pads,
        tracks=[
            Track(net=signal, x1=a.x, y1=a.y, x2=15, y2=a.y, width=0.25, layer="F.Cu"),
            Track(net=signal, x1=15, y1=a.y, x2=b.x, y2=b.y, width=0.25, layer="B.Cu"),
            Track(net="GND", x1=9, y1=10, x2=9, y2=15, width=0.25, layer="F.Cu"),
        ],
        vias=[
            Via(net=signal, x=15, y=a.y, size=0.8, drill=0.4, layers=["F.Cu", "B.Cu"]),
            Via(net="GND", x=9, y=15, size=0.8, drill=0.4, layers=["F.Cu", "B.Cu"]),
        ],
        zones=[Zone(net="GND", layers=["B.Cu"], polygon=inner)],
    )
    return Design(name="demo", format="kicad", source="demo", parts=parts, nets=nets, board=board)


def drc(path: Path, tmp: Path) -> dict:
    out = run_kicad_cli(["pcb", "drc", "--format", "json", "--severity-all"], path, tmp / "drc.json")
    return json.loads(out.read_text())


def kicad_python(script: str, *args: Path) -> subprocess.CompletedProcess:
    python = KICAD_CLI.parents[1] / "Frameworks/Python.framework/Versions/Current/bin/python3"
    if major() >= 11:
        pytest.skip("this KiCad has no Python to look with")
    with kicad_environment() as env:
        return subprocess.run(
            [python, "-c", script, *args], check=True, capture_output=True, text=True, env=env
        )


def test_round_trip_through_the_board_parser(tmp_path):
    want = design()
    path = tmp_path / "out.kicad_pcb"
    write_kicad_pcb(want, path)
    board, parts = read_board(path)
    assert [(p.ref, p.value, p.dnp) for p in parts] == [("R1", "10k", False), ("R2", "1k", True)]
    assert [p.placement for p in parts] == [p.placement for p in want.parts]
    keys = ("ref", "number", "net", "x", "y", "width", "height", "rotation", "shape", "corner")
    for a, b in zip(want.board.pads, board.pads, strict=True):
        for key in keys:
            assert getattr(a, key) == pytest.approx(getattr(b, key)), (a.ref, a.number, key)
    assert board.tracks == want.board.tracks
    assert board.vias == want.board.vias
    assert board.zones == want.board.zones
    assert {frozenset(p) for p in board.outline} == {frozenset(want.board.outline[0])}


@kicad
def test_kicad_accepts_the_board(tmp_path):
    plain, filled = tmp_path / "out.kicad_pcb", tmp_path / "filled.kicad_pcb"
    write_kicad_pcb(design(), plain)
    fill_zones(plain, filled)
    report = drc(filled, tmp_path)
    assert [v for v in report["violations"] if v["severity"] == "error"] == []
    assert report["unconnected_items"] == []
    run_kicad_cli(["pcb", "export", "gerbers"], filled, tmp_path / "g")
    back = (tmp_path / "g/filled-B_Cu.gbl").read_text()
    assert back.count("G36*") >= 1
    run_kicad_cli(["pcb", "export", "drill"], filled, tmp_path / "drill")
    assert "C0.400" in (tmp_path / "drill/filled.drl").read_text()


@kicad
def test_drc_still_sees_real_mistakes(tmp_path):
    bad = design()
    del bad.board.vias[0]
    # KiCad gives a stray track the net of the only pad it touches, so join two pads.
    bad.board.tracks.append(Track(net="GND", x1=9, y1=10, x2=11, y2=10, width=0.25, layer="F.Cu"))
    write_kicad_pcb(bad, tmp_path / "bad.kicad_pcb")
    report = drc(tmp_path / "bad.kicad_pcb", tmp_path)
    assert "shorting_items" in {v["type"] for v in report["violations"]}
    assert report["unconnected_items"]


@kicad
def test_machine_rules_reach_drc(tmp_path):
    machine = Machine(name="coarse", kind="mill", max_layers=2, min_track=0.4, min_gap=0.4,
                      min_drill=0.8, min_annular=0.2, edge_clearance=0.5)  # fmt: skip
    write_kicad_pcb(design(), tmp_path / "m.kicad_pcb", machine)
    found = Counter(v["type"] for v in drc(tmp_path / "m.kicad_pcb", tmp_path)["violations"])
    assert found["track_width"] == 3
    assert found["drill_out_of_range"] == 2


@kicad
def test_machine_gap_replaces_kicads_default_clearance(tmp_path):
    d = design()
    d.board.zones.clear()
    pad = d.board.pads[0]
    d.board.pads.append(pad.model_copy(update={"number": "3", "net": None, "x": pad.x - 1.15}))
    fine = Machine(name="fine", kind="fab", max_layers=2, min_track=0.127, min_gap=0.127,
                   min_drill=0.2, min_annular=0.1, edge_clearance=0.2)  # fmt: skip
    write_kicad_pcb(d, tmp_path / "default.kicad_pcb")
    write_kicad_pcb(d, tmp_path / "fine.kicad_pcb", fine)
    found = [
        "clearance" in {v["type"] for v in drc(tmp_path / f"{n}.kicad_pcb", tmp_path)["violations"]}
        for n in ("default", "fine")
    ]
    assert found == [True, False]


KEEPOUT = [(10.0, 13.0), (20.0, 13.0), (20.0, 18.0), (10.0, 18.0)]
FILLED = """
import sys, pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
[area] = [z for z in board.Zones() if z.GetIsRuleArea()]
[pour] = [z for z in board.Zones() if not z.GetIsRuleArea()]
fill = pcbnew.SHAPE_POLY_SET(pour.GetFilledPolysList(pcbnew.B_Cu))
total = fill.Area()
fill.BooleanIntersection(area.Outline())
print("@@", total / 1e12, fill.Area() / 1e12, area.GetDoNotAllowTracks(), area.GetDoNotAllowVias(),
      area.GetDoNotAllowCopperPour(), area.GetDoNotAllowPads(), area.GetDoNotAllowFootprints())
"""


def with_keepout() -> Design:
    d = design()
    d.board.zones.append(Zone(layers=["B.Cu"], polygon=KEEPOUT, keepout=True))
    return d


def test_keepout_round_trip(tmp_path):
    path = tmp_path / "k.kicad_pcb"
    notes = write_kicad_pcb(with_keepout(), path)
    board, _ = read_board(path)
    assert board.zones == with_keepout().board.zones
    assert any("keep-out" in n for n in notes)
    assert write_kicad_pcb(design(), tmp_path / "plain.kicad_pcb") == []


@kicad
def test_refill_puts_no_copper_in_a_keepout(tmp_path):
    write_kicad_pcb(with_keepout(), tmp_path / "k.kicad_pcb")
    fill_zones(tmp_path / "k.kicad_pcb", tmp_path / "f.kicad_pcb")
    words = kicad_python(FILLED, tmp_path / "f.kicad_pcb").stdout.split("@@")[1].split()
    assert float(words[0]) > 300
    assert float(words[1]) == 0
    assert words[2:] == ["True", "True", "True", "False", "False"]


@kicad
def test_filling_leaves_the_users_settings_alone(tmp_path, monkeypatch):
    seen = {}
    real = subprocess.run

    def spy(args, **options):
        if "-c" in args or "--refill-zones" in args:
            seen.update(options.get("env") or {})
        return real(args, **options)

    monkeypatch.setattr("freppy.export.fill.subprocess.run", spy)
    folder = Path.home() / "Library/Preferences/kicad"
    before = {p: p.read_bytes() for p in folder.glob("*/*.json")}
    write_kicad_pcb(design(), tmp_path / "a.kicad_pcb")
    fill_zones(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb")
    assert "KICAD_CONFIG_HOME" in seen
    assert not Path(seen["KICAD_CONFIG_HOME"]).is_relative_to(folder)
    assert {p: p.read_bytes() for p in folder.glob("*/*.json")} == before


def test_no_connect_pins_survive(tmp_path):
    d = design()
    d.parts[0].pins[0].no_connect = True
    write_kicad_pcb(d, tmp_path / "n.kicad_pcb")
    pin = read_board(tmp_path / "n.kicad_pcb")[1][0].pin("1")
    assert (pin.etype, pin.no_connect) == ("passive", True)


# One of each hard pad kind: thermal vias, slots and unplated holes, offset holes, custom copper.
FOOTPRINTS = [
    "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm_ThermalVias",
    "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
    "Module:RaspberryPi_Pico_Common_Unspecified",
    "RF_Antenna:Texas_SWRA416_868MHz_915MHz",
    "Fiducial:Fiducial_1mm_Mask3mm",
]
READ_PADS = """
import json, sys, pcbnew
out = []
for f in pcbnew.LoadBoard(sys.argv[1]).GetFootprints():
    for p in f.Pads():
        copper = list(p.GetLayerSet().CuStack())
        poly = p.GetEffectivePolygon(copper[0] if copper else pcbnew.F_Cu, pcbnew.ERROR_INSIDE)
        b, d, at = poly.BBox(), p.GetDrillSize(), p.GetPosition()
        out.append([f.GetReference(), p.GetNumber(), bool(copper),
                    [v / 1e6 for v in (b.GetX(), b.GetY(), b.GetRight(), b.GetBottom())],
                    [v / 1e6 for v in (d.x, d.y)], [at.x / 1e6, at.y / 1e6]])
print("@@" + json.dumps(out))
"""


@kicad
@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("rotation", [0.0, 90.0, 33.0])
def test_library_pads_survive_export(tmp_path, side, rotation):
    if not find_footprint("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm"):
        pytest.skip("KiCad footprint libraries are not installed")
    from freppy.parts.kicad import pad_loops
    from freppy.parts.outline import box

    parts, pads = [], []
    for i, name in enumerate(FOOTPRINTS):
        at = Placement(x=60 + 80 * i, y=60, rotation=rotation, side=side)
        parts.append(Part(ref=f"U{i}", footprint=name, placement=at))
        pads += place(load_part(name), f"U{i}", at, {})
    outline = [[(0, 0), (500, 0), (500, 120), (0, 120)]]
    board = Board(outline=outline, layers=["F.Cu", "B.Cu"], pads=pads)
    path = tmp_path / "all.kicad_pcb"
    write_kicad_pcb(Design(name="all", format="kicad", source="x", parts=parts, board=board), path)
    assert path.read_text().count(".CrtYd\"") > len(FOOTPRINTS)

    run = kicad_python(READ_PADS, path)
    found = json.loads(run.stdout.split("@@")[1])
    assert len(found) == len(pads)
    for p, (ref, number, copper, bounds, drill, at) in zip(pads, found, strict=True):
        assert (p.ref, p.number) == (ref, number)
        assert not p.plated or copper == any(n.endswith(".Cu") for n in p.layers)
        assert box([q for loop in pad_loops(p) for q in loop]) == pytest.approx(bounds, abs=0.006)
        assert drill == pytest.approx([p.drill or 0, p.drill_height or p.drill or 0], abs=1e-5)
        if p.drill:
            dx, dy = turn(*p.drill_offset, p.rotation)
            assert at == pytest.approx([p.x + dx, p.y + dy], abs=1e-5)


def test_custom_and_bare_hole_pads_are_stable_over_two_exports(tmp_path):
    d = design()
    square = [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]
    d.board.pads[0] = d.board.pads[0].model_copy(
        update={"shape": "custom", "corner": 0, "polygons": [square, [(0, 0), (2, 0), (0, 2)]]}
    )
    d.board.pads.append(Pad(ref="R1", number="", x=5, y=5, width=2, height=2, corner=1,
                            shape="circle", drill=2, plated=False, layers=[]))  # fmt: skip
    write_kicad_pcb(d, tmp_path / "a.kicad_pcb")
    text = (tmp_path / "a.kicad_pcb").read_text()
    assert text.count("gr_poly") == 1
    assert '(layers "*.Cu" "*.Mask")' in text
    board, parts = read_board(tmp_path / "a.kicad_pcb")
    again = d.model_copy(update={"board": board, "parts": parts})
    write_kicad_pcb(again, tmp_path / "b.kicad_pcb")
    assert read_board(tmp_path / "b.kicad_pcb")[0].pads == board.pads


def test_exports_are_repeatable(tmp_path):
    write_kicad_pcb(design(), tmp_path / "a.kicad_pcb")
    write_kicad_pcb(design(), tmp_path / "b.kicad_pcb")
    assert (tmp_path / "a.kicad_pcb").read_bytes() == (tmp_path / "b.kicad_pcb").read_bytes()


def test_never_overwrites(tmp_path):
    path = tmp_path / "a.kicad_pcb"
    path.write_text("mine")
    with pytest.raises(FileExistsError):
        write_kicad_pcb(design(), path)
    link = tmp_path / "link.kicad_pcb"
    link.symlink_to(tmp_path / "elsewhere.kicad_pcb")
    with pytest.raises(FileExistsError):
        write_kicad_pcb(design(), link)
    with pytest.raises(FileExistsError):
        fill_zones(path, path)
    assert path.read_text() == "mine"
    assert not (tmp_path / "elsewhere.kicad_pcb").exists()

    (tmp_path / "b.kicad_pro").write_text("mine")
    machine = Machine(name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.1, min_drill=0.2,
                      min_annular=0.1, edge_clearance=0.2)  # fmt: skip
    with pytest.raises(FileExistsError):
        write_kicad_pcb(design(), tmp_path / "b.kicad_pcb", machine)
    assert not (tmp_path / "b.kicad_pcb").exists()


def broken(change) -> Design:
    d = design()
    change(d)
    return d


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda d: setattr(d, "board", None), "no board"),
        (lambda d: d.board.outline.clear(), "no outline"),
        (lambda d: setattr(d.board.pads[0], "net", "OTHER"), "the netlist says"),
        (lambda d: d.nets[0].nodes.append(Pinned(ref="R9", pin="1")), "R9.1"),
        (lambda d: d.nets[0].nodes.append(Pinned(ref="R1", pin="2")), "is on both"),
        (lambda d: d.parts.append(Part(ref="U1", pins=[Pin(number="1")])), "without pads"),
        (lambda d: setattr(d.board.pads[0], "x", math.nan), "coordinate"),
        (lambda d: setattr(d.board.pads[0], "layers", ["Evil.Cu"]), "unknown copper layer"),
        (lambda d: setattr(d.board.pads[0], "layers", []), "no layer"),
        (lambda d: setattr(d.board.tracks[0], "width", 0), "no width"),
        (lambda d: setattr(d.board.vias[0], "drill", 0.8), "copper ring"),
    ],
)
def test_broken_designs_are_refused(tmp_path, change, reason):
    with pytest.raises(ExportError, match=reason):
        write_kicad_pcb(broken(change), tmp_path / "x.kicad_pcb")
    assert not list(tmp_path.iterdir())


def test_untrusted_text_cannot_break_out_of_a_string(tmp_path):
    d = design()
    d.parts[0].value = '") (net 9 "x\n\x00'
    path = tmp_path / "x.kicad_pcb"
    write_kicad_pcb(d, path)
    board, parts = read_board(path)
    assert parts[0].value == '") (net 9 "x\n'
    assert len(board.pads) == 4


def test_a_footprint_name_never_reads_a_file(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("freppy.export.footprints.find_footprint", lambda *a: seen.append(a))
    d = design()
    d.parts[0].footprint = "/etc/hosts"
    d.parts[1].footprint = "../secret.kicad_mod"
    write_kicad_pcb(d, tmp_path / "x.kicad_pcb")
    assert seen == []


def test_tscircuit_pads_get_mask_and_paste(tmp_path):
    d = design()
    d.format = "tscircuit"
    for p in d.board.pads:
        p.layers = [n for n in p.layers if n.endswith(".Cu")]
    path = tmp_path / "x.kicad_pcb"
    write_kicad_pcb(d, path)
    assert '(layers "F.Cu" "F.Mask" "F.Paste")' in path.read_text()
    assert '(layers "B.Cu" "B.Mask" "B.Paste")' in path.read_text()


def test_four_layers(tmp_path):
    d = design()
    d.board.layers = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    d.board.vias[0].layers = ["F.Cu", "In1.Cu"]
    path = tmp_path / "x.kicad_pcb"
    write_kicad_pcb(d, path)
    board, _ = read_board(path)
    assert board.layers == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert board.vias[0].layers == ["F.Cu", "In1.Cu"]
    if KICAD_CLI.is_file():
        drc(path, tmp_path)


ENABLE_LOW = Path(__file__).parents[1] / "engine/boards/enable_low/enable_low.kicad_pcb"
LIBRARY_ISSUES = ("lib_footprint_mismatch", "lib_footprint_issues")


def library_issues(path: Path, tmp: Path) -> list:
    return [v for v in drc(path, tmp)["violations"] if v["type"] in LIBRARY_ISSUES]


@kicad
def test_footprints_still_match_their_library(tmp_path):
    out = tmp_path / "x.kicad_pcb"
    assert write_kicad_pcb(load(ENABLE_LOW), out) == []
    assert library_issues(ENABLE_LOW, tmp_path) == library_issues(out, tmp_path) == []


@kicad
@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("rotation", [0.0, 90.0, 33.0])
def test_footprints_from_the_library_match_it(tmp_path, side, rotation):
    if not find_footprint("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm"):
        pytest.skip("KiCad footprint libraries are not installed")
    parts, pads = [], []
    for i, name in enumerate([*FOOTPRINTS, "RF_Module:ESP32-WROOM-32"]):
        at = Placement(x=60 + 80 * i, y=60, rotation=rotation, side=side)
        parts.append(Part(ref=f"U{i}", footprint=name, placement=at))
        pads += place(load_part(name), f"U{i}", at, {})
    outline = [[(0, 0), (560, 0), (560, 120), (0, 120)]]
    board = Board(outline=outline, layers=["F.Cu", "B.Cu"], pads=pads)
    path = tmp_path / "all.kicad_pcb"
    write_kicad_pcb(Design(name="all", format="kicad", source="x", parts=parts, board=board), path)
    # KiCad 9.0.7 reports this footprint even when KiCad itself places it.
    found = [v for v in library_issues(path, tmp_path) if "RaspberryPi_Pico" not in v["description"]]
    assert found == []


@kicad
def test_a_moved_part_with_a_new_value_keeps_its_drawings(tmp_path):
    d = load(ENABLE_LOW)
    part = d.part("C2")
    at = part.placement
    for p in d.board.pads:
        if p.ref == "C2":
            dx, dy = turn(p.x - at.x, p.y - at.y, 45)
            p.x, p.y, p.rotation = at.x + dx + 1, at.y + dy, (p.rotation + 45) % 360
    part.placement = at.model_copy(update={"x": at.x + 1, "rotation": at.rotation + 45})
    part.value = "4u7"
    out = tmp_path / "x.kicad_pcb"
    assert write_kicad_pcb(d, out) == []
    assert library_issues(out, tmp_path) == []
    assert {p.ref: p.value for p in read_board(out)[1]}["C2"] == "4u7"


def test_changed_pads_win_over_the_stored_footprint(tmp_path):
    d = load(ENABLE_LOW)
    pad = next(p for p in d.board.pads if p.ref == "R1")
    pad.width += 0.3
    notes = write_kicad_pcb(d, tmp_path / "x.kicad_pcb")
    assert any("R1" in n and "differ" in n for n in notes)
    pads = read_board(tmp_path / "x.kicad_pcb")[0].pads
    assert next(p for p in pads if (p.ref, p.number) == ("R1", pad.number)).width == pad.width


@kicad
def test_footprint_keepouts_are_not_doubled(tmp_path):
    if not find_footprint("RF_Module", "ESP32-WROOM-32"):
        pytest.skip("KiCad footprint libraries are not installed")
    at = Placement(x=60, y=60, rotation=90)
    name = "RF_Module:ESP32-WROOM-32"
    outline = [[(0, 0), (120, 0), (120, 120), (0, 120)]]
    board = Board(outline=outline, layers=["F.Cu", "B.Cu"], pads=place(load_part(name), "U1", at, {}))
    d = Design(name="a", format="kicad", source="x", board=board,
               parts=[Part(ref="U1", footprint=name, placement=at)])  # fmt: skip
    write_kicad_pcb(d, tmp_path / "a.kicad_pcb")
    first = load(tmp_path / "a.kicad_pcb")
    assert len(first.board.zones) == 1
    write_kicad_pcb(first, tmp_path / "b.kicad_pcb")
    assert load(tmp_path / "b.kicad_pcb").board.zones == first.board.zones
    assert library_issues(tmp_path / "b.kicad_pcb", tmp_path) == []


@kicad
def test_a_track_below_the_machine_minimum_is_reported(tmp_path):
    machine = Machine(name="m", kind="fab", max_layers=2, min_track=0.15, min_gap=0.15,
                      min_drill=0.2)  # fmt: skip
    found = {}
    for width, limits in ((0.18, machine), (0.14, machine), (0.14, None)):
        d = load(ENABLE_LOW)
        d.board.tracks[0].width = width
        path = tmp_path / f"{width}-{bool(limits)}.kicad_pcb"
        write_kicad_pcb(d, path, limits)
        issues = drc(path, tmp_path)["violations"]
        found[width, bool(limits)] = [v["description"] for v in issues if v["type"] == "track_width"]
    # Without a limit KiCad 11 takes its own 0.2 mm.
    assert found[0.18, True] == [] and (found[0.14, False] == [] or major() >= 11)
    [thin] = found[0.14, True]
    assert "0.1500 mm" in thin and "0.1400 mm" in thin


def test_unpublished_machine_limits_are_left_out(tmp_path):
    machine = Machine(name="m", kind="fab", max_layers=2, min_track=0.2, min_gap=0.15, min_drill=0.2)
    write_kicad_pcb(design(), tmp_path / "x.kicad_pcb", machine)
    project = json.loads((tmp_path / "x.kicad_pro").read_text())
    rules = project["board"]["design_settings"]["rules"]
    assert None not in rules.values()
    assert "min_copper_edge_clearance" not in rules and "min_via_annular_width" not in rules


FILL_AREA = """
import sys, pcbnew
[pour] = pcbnew.LoadBoard(sys.argv[1]).Zones()
print("@@", pcbnew.SHAPE_POLY_SET(pour.GetFilledPolysList(pcbnew.B_Cu)).Area() / 1e12)
"""


@kicad
def test_custom_rules_shape_the_fill(tmp_path):
    rule = '(version 1)\n(rule wide (constraint clearance (min 1.5mm)) (condition "A.Type == \'Zone\'"))\n'
    areas = []
    for name in ("plain", "ruled"):
        source = tmp_path / f"{name}.kicad_pcb"
        write_kicad_pcb(design(), source)
        if name == "ruled":
            source.with_suffix(".kicad_dru").write_text(rule)
        fill_zones(source, tmp_path / f"{name}-filled.kicad_pcb")
        run = kicad_python(FILL_AREA, tmp_path / f"{name}-filled.kicad_pcb")
        areas.append(float(run.stdout.split("@@")[1]))
    assert areas[1] < areas[0] - 5
