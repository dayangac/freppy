import pytest

from freppy.ingest.errors import IngestError
from freppy.ingest.kicad_board import parse_board


def _pad(board, ref, number):
    return next(p for p in board.pads if (p.ref, p.number) == (ref, number))


def test_pads_are_absolute_and_rotated(tiny_board):
    board, _, _ = parse_board(tiny_board)
    pad = _pad(board, "U1", "1")
    assert (pad.x, pad.y, pad.rotation) == (109, 102, 90)
    assert (pad.width, pad.height, pad.net) == (1, 0.5, "/OUT/A")
    back = _pad(board, "R1", "1")
    assert (back.x, back.y, back.layers) == (120.5, 100, ["B.Cu", "B.Mask"])


def test_through_hole_pads_reach_every_copper_layer(tiny_board):
    board, _, _ = parse_board(tiny_board)
    assert board.layers == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    pad = _pad(board, "J1", "A1")
    assert pad.layers[:4] == board.layers
    assert (pad.drill, pad.drill_height, pad.corner) == (0.6, 1.4, 0.6)
    offset = _pad(board, "J1", "B12")
    assert (offset.x, offset.drill_offset, offset.drill_height) == (118.2, (-0.2, 0), None)


def test_unplated_hole_has_no_copper_and_paste_only_pads_are_kept(tiny_board):
    board, parts, _ = parse_board(tiny_board)
    hole = _pad(board, "J1", "")
    assert (hole.layers, hole.drill, hole.plated) == (["F.Mask", "B.Mask"], 2, False)
    assert _pad(board, "U1", "").layers == ["F.Paste"]
    assert "" not in [p.number for p in parts[0].pins]


def test_board_only_parts_have_pins_and_nets(tiny_board):
    _, parts, _ = parse_board(tiny_board)
    by_ref = {p.ref: p for p in parts}
    assert set(by_ref) == {"U1", "R1", "J1"}
    connector = by_ref["J1"]
    assert (connector.value, connector.mpn, connector.dnp) == ('HDR (rev "B")', "HDR-2", True)
    assert [(p.number, p.name, p.net) for p in connector.pins] == [
        ("A1", "GND", "GND"),
        ("B12", "", "VCC"),
    ]
    assert by_ref["U1"].pin("3").net is None
    assert by_ref["R1"].placement.side == "bottom"


def test_tracks_vias_zones_and_outline(tiny_board):
    board, _, _ = parse_board(tiny_board)
    assert {t.net for t in board.tracks} == {"/OUT/A"}
    assert (board.tracks[0].x1, board.tracks[-1].x2, board.tracks[-1].y2) == (109, 112, 103)
    assert len(board.tracks) > 3
    assert [v.layers for v in board.vias] == [board.layers, ["F.Cu", "In1.Cu"]]
    assert [(z.net, z.layers, z.keepout) for z in board.zones] == [
        ("GND", ["In1.Cu", "In2.Cu"], False),
        (None, ["F.Cu"], True),
    ]
    assert board.zones[1].polygon == [(120, 110), (125, 110), (125, 115)]
    assert len(board.zones[0].polygon) > 4
    assert len(board.outline) == 2
    assert board.thickness == 1.2


def test_kicad_7_text_fields_and_kicad_10_net_names():
    old = """(kicad_pcb (version 20221018) (layers (0 "F.Cu" signal) (31 "B.Cu" signal)) (net 0 "") (net 1 "A")
      (footprint "L:R" (layer "F.Cu") (tstamp 1) (at 1 2)
        (fp_text reference "R1" (at 0 0) (layer "F.SilkS")) (fp_text value "1k" (at 0 0) (layer "F.Fab"))
        (pad "1" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 1 "A")))
      (segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 1) (tstamp 2)))"""
    board, parts, _ = parse_board(old)
    assert (parts[0].ref, parts[0].value, parts[0].placement.rotation) == ("R1", "1k", 0)
    assert board.pads[0].net == board.tracks[0].net == "A"

    new = """(kicad_pcb (version 20260206) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
      (footprint "L:R" (layer "F.Cu") (at 1 2) (property "Reference" "R1") (property "Value" "1k")
        (pad "1" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net "A")))
      (via (at 0 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A")))"""
    board, _, _ = parse_board(new)
    assert board.pads[0].net == board.vias[0].net == "A"


def test_repeated_references_stay_distinct():
    footprint = """(footprint "L:H" (layer "F.Cu") (at 0 0) (property "Reference" "REF**")
      (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))"""
    board, parts, _ = parse_board(f'(kicad_pcb (layers (0 "F.Cu" signal)) {footprint} {footprint})')
    assert [p.ref for p in parts] == [p.ref for p in board.pads] == ["REF**", "REF**_2"]


def test_custom_pad_keeps_its_anchor_and_outlines():
    board, _, _ = (
        parse_board("""(kicad_pcb (layers (0 "F.Cu" signal)) (footprint "L:X" (layer "F.Cu") (at 10 10)
      (property "Reference" "U1") (pad "1" smd custom (at 0 0) (size 1 1) (layers "F.Cu")
      (primitives (gr_poly (pts (xy 0 -0.5) (xy 3 -0.5) (xy 3 0.5) (xy 0 0.5)) (width 0))))))""")
    )
    pad = board.pads[0]
    assert (pad.x, pad.y, pad.width, pad.height, pad.shape) == (10, 10, 1, 1, "custom")
    assert pad.polygons[1] == [(0, -0.5), (3, -0.5), (3, 0.5), (0, 0.5)]


@pytest.mark.parametrize(
    "text", ["(kicad_sch)", '(kicad_pcb (zone (layer "F.Cu") (polygon (pts (xy 1)))))']
)
def test_wrong_or_malformed_files_raise(text):
    with pytest.raises(IngestError):
        parse_board(text)


def _area(tracks: str) -> str:
    return f"""(zone (net 0) (net_name "") (layer "F.Cu")
      (keepout (tracks {tracks}) (vias allowed) (pads allowed) (copperpour not_allowed))
      (polygon (pts (xy 1 1) (xy 2 1) (xy 2 2))))"""


def test_rule_areas_that_allow_tracks_are_reported_not_treated_as_keepouts():
    inside = f'(footprint "L:X" (layer "F.Cu") (at 9 9 90) {_area("not_allowed")})'
    board, _, warnings = parse_board(
        f'(kicad_pcb (layers (0 "F.Cu" signal)) {_area("allowed")} {inside})'
    )
    assert [(z.keepout, z.polygon) for z in board.zones] == [(True, [(1, 1), (2, 1), (2, 2)])]
    assert len(warnings) == 1 and warnings[0].startswith("1 rule area")


def _filled(
    fills: str, thickness: str = "(filled_areas_thickness no)", version: int = 20241229
) -> tuple:
    return parse_board(f"""(kicad_pcb (version {version}) (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
      (zone (net 1) (net_name "A") (layers "F.Cu" "B.Cu") {thickness}
        (polygon (pts (xy 0 0) (xy 9 0) (xy 9 9))) {fills}))""")


def test_saved_fills_are_read_per_layer():
    board, _, warnings = _filled("""
      (filled_polygon (layer "B.Cu") (island) (pts (xy 1 1) (xy -2.5 1)\n(xy 2 1e-1)))
      (filled_polygon (layer "B.Cu") (pts (xy 5 5) (xy 6 5) (xy 6 6)))
      (filled_polygon (layer "F.Cu")
        (pts (xy 3 0) (arc (start 1 0) (mid 0 1) (end -1 0)) (xy 0 -3)))""")
    filled = board.zones[0].filled
    assert filled["B.Cu"] == [[(1, 1), (-2.5, 1), (2, 0.1)], [(5, 5), (6, 5), (6, 6)]]
    arc = filled["F.Cu"][0]
    assert (arc[0], arc[1], arc[-1]) == ((3, 0), (1, 0), (0, -3)) and len(arc) > 5
    assert warnings == []


def test_fills_without_the_thickness_flag_are_read_only_from_kicad_10():
    fill = '(filled_polygon (layer "F.Cu") (pts (xy 1 1) (xy 2 1) (xy 2 2)))'
    board, _, warnings = _filled(fill, "", 20171130)
    assert board.zones[0].filled == {}
    assert "old KiCad format" in warnings[0]
    board, _, warnings = _filled(fill, "", 20260206)
    assert board.zones[0].filled == {"F.Cu": [[(1, 1), (2, 1), (2, 2)]]} and warnings == []


@pytest.mark.parametrize(
    ("setting", "solid"),
    [("yes (clearance 0.2)", True), ("(clearance 0.2)", False), ("thru_hole_only (clearance 0)", False)],
)  # fmt: skip
def test_zones_that_join_pads_without_spokes(tiny_board, setting, solid):
    text = tiny_board.replace("(connect_pads (clearance 0.2))", f"(connect_pads {setting})")
    zones = parse_board(text)[0].zones
    assert [z.solid for z in zones if not z.keepout] == [solid]
    assert not any(z.solid for z in zones if z.keepout)
