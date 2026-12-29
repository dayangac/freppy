from __future__ import annotations

import json

import pytest

from freppy.ingest import native_checks
from freppy.ingest.kicad_cli import kicad_workspace, run_kicad_cli
from freppy.ingest.mask_zones import show_mask_zones

BOX = "(xy 8 8) (xy 14 8) (xy 14 12) (xy 8 12)"
ZONE_ID = "00000000-0000-0000-0000-0000000000aa"


def pad(ref: str, x: float, net: int, side: str = "F") -> str:
    return f"""
  (footprint "t:{ref}" (layer "{side}.Cu") (uuid "00000000-0000-0000-0000-00000000{ord(ref):04x}")
    (at {x} 10)
    (property "Reference" "{ref}1" (at 0 -4) (layer "{side}.Fab"))
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "{side}.Cu" "{side}.Mask")
      (net {net} "N{net}") (uuid "00000000-0000-0000-0001-00000000{ord(ref):04x}")))"""


def zone(side: str = "F", name: str = "", filled: bool = True) -> str:
    fill = f'(filled_polygon (layer "{side}.Mask") (pts {BOX}))' if filled else ""
    named = f'(name "{name}")' if name else ""
    return f"""
  (zone (net 0) (net_name "") (layer "{side}.Mask") (uuid "{ZONE_ID}") {named}
    (hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.1)
    (filled_areas_thickness no) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts {BOX})) {fill})"""


RECT = """
  (gr_rect (start 8 8) (end 14 12) (stroke (width 0) (type solid)) (fill yes) (layer "F.Mask")
    (uuid "00000000-0000-0000-0000-0000000000bb"))"""


def board(*items: str) -> str:
    return f"""(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
  (general (thickness 1.6)) (paper "A4")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user)
    (25 "Edge.Cuts" user) (35 "F.Fab" user) (33 "B.Fab" user))
  (setup (pad_to_mask_clearance 0))
  (net 0 "") (net 1 "N1") (net 2 "N2") (net 3 "GND")
  (gr_rect (start 0 0) (end 22 20) (stroke (width 0.1) (type solid)) (fill no)
    (layer "Edge.Cuts") (uuid "00000000-0000-0000-0000-0000000000cc")){"".join(items)}
)
"""


def bridges(folder, text: str) -> list:
    path = folder / "b.kicad_pcb"
    path.write_text(text)
    found = native_checks(path)
    assert not [f for f in found if f.rule.endswith("not_run")], found
    assert path.read_text() == text
    return [f for f in found if f.rule == "drc_solder_mask_bridge"]


def track(net: int, side: str = "F") -> str:
    return f"""
  (segment (start 7 11.5) (end 15 11.5) (width 0.3) (layer "{side}.Cu") (net {net})
    (uuid "00000000-0000-0000-0000-0000000000dd"))"""


# A resistor with a ground track beside it, under one opening of the mask.
TWO = (pad("A", 9.5, 1), pad("B", 12.5, 2), track(3))
ONE = (pad("A", 9.5, 1), pad("B", 12.5, 1), track(1))


@pytest.mark.usefixtures("tiny")
def test_a_mask_zone_is_checked_like_a_rectangle(tmp_path):
    drawn = bridges(tmp_path, board(*TWO, RECT))
    poured = bridges(tmp_path, board(*TWO, zone(name="bare strip")))
    # KiCad 9 names two of the three gaps, KiCad 11 all.
    assert len(drawn) == len(poured) in (2, 3)
    assert {f.severity for f in poured} == {"error"}
    for f in poured:
        assert 'Zone "bare strip" on F.Mask' in f.detail and "Polygon" not in f.detail
    assert bridges(tmp_path, board(*ONE, zone())) == []


@pytest.mark.usefixtures("tiny")
def test_the_back_is_checked_and_an_empty_zone_adds_nothing(tmp_path):
    back = (pad("A", 9.5, 1, "B"), pad("B", 12.5, 2, "B"), track(3, "B"))
    found = bridges(tmp_path, board(*back, zone("B")))
    assert len(found) in (2, 3) and "Zone on B.Mask" in found[0].detail
    assert bridges(tmp_path, board(*TWO, zone(filled=False))) == []


@pytest.mark.usefixtures("tiny")
def test_ids_stay_the_same_from_run_to_run(tmp_path):
    text = board(*TWO, zone())
    assert [f.id for f in bridges(tmp_path, text)] == [f.id for f in bridges(tmp_path, text)]


@pytest.mark.usefixtures("tiny")
def test_other_boards_and_other_commands_get_the_same_bytes(tmp_path, tiny_board):
    for text in (tiny_board, board(*TWO, RECT), board(*TWO, zone(filled=False))):
        path = tmp_path / "same.kicad_pcb"
        path.write_bytes(text.replace("\n", "\r\n").encode())
        assert show_mask_zones(path) == {}
        assert path.read_bytes() == text.replace("\n", "\r\n").encode()
    source = tmp_path / "b.kicad_pcb"
    source.write_text(board(*TWO, zone()))
    with kicad_workspace(source) as workspace:
        assert workspace.copy_of(source).read_text() == source.read_text()
    made = run_kicad_cli(["pcb", "drc", "--format", "json"], source, tmp_path / "plain.json")
    kinds = [v["type"] for v in json.loads(made.read_text())["violations"]]
    assert "solder_mask_bridge" not in kinds


@pytest.mark.usefixtures("tiny")
def test_a_zone_inside_a_footprint_opens_no_mask(tmp_path):
    """KiCad plots no opening for it, so the made board has none either."""
    owner = pad("A", 9.5, 1).rstrip()[:-1] + zone() + ")"
    assert bridges(tmp_path, board(owner, *TWO[1:])) == []
