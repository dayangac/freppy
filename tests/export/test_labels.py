from __future__ import annotations

import json
import math

import pytest
from test_export import (
    ENABLE_LOW,
    design,
    drc,
    kicad,
    kicad_python,
    library_issues,
    place,
)

from freppy.export import silkscreen, write_kicad_pcb
from freppy.ingest import load
from freppy.ingest.kicad_cli import major
from freppy.models import Board, Design, Label, Machine, Part, Placement, Track
from freppy.parts import load_part
from freppy.parts.kicad import find_footprint

TEXTS = """
import json, sys, pcbnew
out = {}
for f in pcbnew.LoadBoard(sys.argv[1]).GetFootprints():
    t = f.Reference()
    c, b = t.GetPosition(), t.GetBoundingBox().GetCenter()
    out[t.GetText()] = {"at": [c.x / 1e6, c.y / 1e6], "middle": [b.x / 1e6, b.y / 1e6],
        "angle": t.GetTextAngleDegrees(), "layer": pcbnew.BOARD.GetStandardLayerName(t.GetLayer()),
        "mirror": t.IsMirrored(), "shown": t.IsVisible(),
        "size": t.GetTextHeight() / 1e6, "pen": t.GetTextThickness() / 1e6}
print("@@" + json.dumps(out))
"""


def texts(path) -> dict:
    return json.loads(kicad_python(TEXTS, path).stdout.split("@@")[1])


@kicad
@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("name", ["Resistor_SMD:R_0603_1608Metric", "Nowhere:Unknown"])
def test_labels_land_where_the_board_wants_them(tmp_path, side, name):
    if not find_footprint("Resistor_SMD", "R_0603_1608Metric"):
        pytest.skip("KiCad footprint libraries are not installed")
    parts, pads = [], []
    for i, turned in enumerate((0, 90, 33, 180)):
        at = Placement(x=20 + 20 * i, y=20, rotation=turned, side=side)
        label = Label(x=at.x + 3, y=at.y - 4, rotation=90 * (i % 2), size=1.4, thickness=0.2,
                      hidden=i == 3)  # fmt: skip
        parts.append(Part(ref=f"R{i}", footprint=name, placement=at, label=label))
        pads += place(load_part("Resistor_SMD:R_0603_1608Metric"), f"R{i}", at, {})
    board = Board(outline=[[(0, 0), (100, 0), (100, 40), (0, 40)]], layers=["F.Cu", "B.Cu"], pads=pads)
    path = tmp_path / "x.kicad_pcb"
    write_kicad_pcb(Design(name="x", format="kicad", source="x", parts=parts, board=board), path)
    found = texts(path)
    for p in parts:
        t, want = found[p.ref], p.label
        assert math.dist(t["at"], (want.x, want.y)) < 1e-5
        assert math.dist(t["middle"], (want.x, want.y)) < 0.15
        assert t["angle"] % 180 == pytest.approx(want.rotation)
        assert (t["layer"], t["mirror"]) == (("B" if side == "bottom" else "F") + ".Silkscreen", side == "bottom")
        assert (t["size"], t["pen"], t["shown"]) == (1.4, 0.2, not want.hidden)
    assert name.startswith("Nowhere") or library_issues(path, tmp_path) == []


@kicad
def test_parts_without_a_label_keep_their_text(tmp_path):
    d = load(ENABLE_LOW)
    d.part("C2").label = Label(x=118, y=104)
    write_kicad_pcb(d, tmp_path / "x.kicad_pcb")
    before, after = texts(ENABLE_LOW), texts(tmp_path / "x.kicad_pcb")
    assert after.pop("C2")["at"] == [118, 104]
    before.pop("C2")
    assert after == before


SILK = """
import json, sys, pcbnew
out = {}
for f in pcbnew.LoadBoard(sys.argv[1]).GetFootprints():
    box = pcbnew.BOX2I()
    for g in f.GraphicalItems():
        if g.IsOnLayer(pcbnew.F_SilkS) or g.IsOnLayer(pcbnew.B_SilkS):
            if isinstance(g, pcbnew.PCB_SHAPE):
                box.Merge(g.GetBoundingBox())
    out[f.GetReference()] = [v / 1e6 for v in (box.GetX(), box.GetY(), box.GetRight(), box.GetBottom())]
print("@@" + json.dumps(out))
"""


@kicad
def test_silkscreen_lines_are_where_kicad_draws_them():
    want = json.loads(kicad_python(SILK, ENABLE_LOW).stdout.split("@@")[1])
    lines = silkscreen(load(ENABLE_LOW))
    assert {s.ref for s in lines} == set(want)
    for ref, bounds in want.items():
        mine = [(x, y, s.width / 2) for s in lines if s.ref == ref for x, y in s.points]
        got = [min(x - w for x, _, w in mine), min(y - w for _, y, w in mine),
               max(x + w for x, _, w in mine), max(y + w for _, y, w in mine)]  # fmt: skip
        assert got == pytest.approx(bounds, abs=0.02), ref


@kicad
def test_copper_too_near_a_hole_is_reported(tmp_path):
    d = design()
    d.board.zones.clear()
    d.board.layers = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    via = d.board.vias[0]
    # The track edge is 0.375 mm from the hole's edge.
    d.board.tracks.append(
        Track(net="GND", x1=via.x - 0.7, y1=via.y, x2=via.x - 0.7, y2=via.y + 3, width=0.25,
              layer="In1.Cu")
    )  # fmt: skip
    d.board.vias[0] = via.model_copy(update={"size": 0.5})
    found = []
    for name, gap in (("none", None), ("small", 0.3), ("big", 0.6)):
        machine = Machine(name="m", kind="fab", max_layers=4, min_track=0.1, min_gap=0.1,
                          min_drill=0.2, min_hole_gap=gap)  # fmt: skip
        write_kicad_pcb(d, tmp_path / f"{name}.kicad_pcb", machine)
        rules = json.loads((tmp_path / f"{name}.kicad_pro").read_text())
        rules = rules["board"]["design_settings"]["rules"]
        assert rules.get("min_hole_clearance") == gap
        issues = drc(tmp_path / f"{name}.kicad_pcb", tmp_path)["violations"]
        found.append([v["description"] for v in issues if v["type"] == "hole_clearance"])
    assert found[0] == found[1] == []
    assert found[2] and all("0.6000 mm" in text for text in found[2])


@kicad
def test_text_under_the_makers_limit_is_reported(tmp_path):
    d = design()
    d.parts[0].label = Label(x=10, y=7, size=0.8, thickness=0.1)
    found = []
    for name, limits in (("none", {}), ("maker", {"min_text": 1.0, "min_text_width": 0.15})):
        machine = Machine(name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.1,
                          min_drill=0.2, **limits)  # fmt: skip
        write_kicad_pcb(d, tmp_path / f"{name}.kicad_pcb", machine)
        rules = json.loads((tmp_path / f"{name}.kicad_pro").read_text())
        rules = rules["board"]["design_settings"]["rules"]
        assert rules.get("min_text_height") == limits.get("min_text")
        assert rules.get("min_text_thickness") == limits.get("min_text_width")
        issues = drc(tmp_path / f"{name}.kicad_pcb", tmp_path)["violations"]
        found.append({v["type"]: v["description"] for v in issues if v["type"].startswith("text_")})
    assert "1.0000 mm" in found[1]["text_height"] and "0.8000 mm" in found[1]["text_height"]
    # KiCad 11 no longer reports thin text; freppy's own check does.
    assert major() >= 11 or "0.1500 mm" in found[1]["text_thickness"]
    assert "1.0000 mm" not in str(found[0])
