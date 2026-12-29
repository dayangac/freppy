import json
import math
import shutil

import pytest

from freppy.ingest import load
from freppy.ingest.geometry import rotate
from freppy.ingest.kicad_board import parse_board

POLY = '(fp_poly (pts (xy -0.6 -0.2) (xy 0.6 -0.2) (xy 0.6 0.2) (xy -0.6 0.2)) (layer "F.Cu"))'


def _line(x1, x2, layer="F.Cu", width=0.2, kind="fp_line"):
    return (
        f"({kind} (start {x1} 0) (end {x2} 0) (stroke (width {width}) (type solid)) "
        f'(layer "{layer}"))'
    )


def _read(inside: str = "", on_board: str = "", at=(-1, 1)):
    pads = "".join(
        f'(pad "{n}" smd rect (at {x} 0 30) (size 1 1) (layers "F.Cu" "F.Mask") (net {n} "N{n}"))'
        for n, x in enumerate(at, 1)
    )
    board, (part,), warnings = parse_board(f"""(kicad_pcb (version 20241229)
      (layers (0 "F.Cu" signal) (31 "B.Cu" signal)) (net 1 "N1") (net 2 "N2")
      (footprint "J:B" (layer "F.Cu") (at 50 50 30) (property "Reference" "JP1" (layer "F.SilkS"))
        {inside} {pads}) {on_board})""")
    return board, part, warnings


def _area(polygon):
    pairs = zip(polygon, polygon[1:] + polygon[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


@pytest.mark.parametrize(
    "drawing",
    [
        POLY,
        _line(-0.6, 0.6),
        _line(-0.6, 0) + _line(0, 0.6),
        '(fp_rect (start -3 -3) (end 3 3) (width 0) (fill solid) (layer "F.Cu"))',
    ],
)
def test_drawings_that_bridge_pads_join_them(drawing):
    board, part, warnings = _read(drawing)
    assert part.joined == [["1", "2"]]
    assert {(c.ref, c.net, c.layer) for c in board.copper} == {("JP1", None, "F.Cu")}
    assert warnings == []


@pytest.mark.parametrize(
    "drawing",
    [
        _line(-0.6, 0.2),
        _line(-0.6, 0.6, "B.Cu"),
        '(fp_rect (start -3 -3) (end 3 3) (width 0.1) (fill none) (layer "F.Cu"))',
    ],
)
def test_other_copper_drawings_are_read_but_join_nothing(drawing):
    board, part, warnings = _read(drawing)
    assert board.copper and part.joined == [] and warnings == []


def test_drawings_become_filled_polygons_on_the_board():
    board, _, _ = _read(POLY)
    (shape,) = board.copper
    corner = math.dist(shape.polygon[0], (50, 50)), _area(shape.polygon)
    assert corner == pytest.approx((math.hypot(0.6, 0.2), 0.48), abs=1e-5)
    assert shape.polygon[0] == pytest.approx((49.380385, 50.126795), abs=1e-5)

    ring = '(gr_circle (center 0 0) (end 2 0) (width 0.5) (fill none) (layer "B.Cu") (net 2))'
    disc = '(gr_circle (center 0 0) (end 2 0) (width 0) (fill solid) (layers "F.Cu" "B.Cu"))'
    empty = '(gr_circle (center 0 0) (end 2 0) (width 0) (fill none) (layer "F.Cu"))'
    board, _, _ = _read("", ring + disc + empty)
    half, other, front, back = board.copper
    assert (half.ref, half.net, half.layer, other.net) == ("", "N2", "B.Cu", "N2")
    assert _area(half.polygon) * 2 == pytest.approx(math.tau * 2 * 0.5, rel=0.005)
    assert (front.net, front.layer, back.layer) == (None, "F.Cu", "B.Cu")
    assert _area(front.polygon) == pytest.approx(math.pi * 4, rel=0.005)


def test_silkscreen_and_hidden_text_are_no_copper():
    hidden = '(property "MPN" "X" (at 0 0) (layer "F.Cu") (hide yes))'
    board, part, warnings = _read(_line(-1, 1, "F.SilkS") + hidden)
    assert (board.copper, part.joined, warnings) == ([], [], [])


def test_copper_text_keeps_its_warning():
    text = '(fp_text user "A" (at 0 0) (layer "F.Cu"))'
    _, _, warnings = _read(text, '(gr_text "V1" (at 0 0) (layer "F.Cu"))')
    assert warnings == ["copper text is not represented: JP1, the board"]


def test_a_board_drawing_is_copper_but_not_part_of_the_footprint():
    line = '(gr_line (start 49.4 50.346) (end 50.6 49.654) (width 0.2) (layer "F.Cu"))'
    board, part, _ = _read("", line)
    assert len(board.copper) == 1 and part.joined == []


def test_overlapping_pads_are_joined_only_when_declared_as_a_net_tie():
    tie = '(net_tie_pad_groups "1, 2")'
    assert _read(tie, at=(-0.4, 0.4))[1].joined == [["1", "2"]]
    assert _read(at=(-0.4, 0.4))[1].joined == []
    assert _read(tie)[1].joined == []
    assert _read(tie, at=(-0.4, 0.4, 0.8))[1].joined == [["1", "2"]]


def test_joined_survives_the_merge_with_the_schematic(tiny, tmp_path):
    copy = tmp_path / "tiny"
    shutil.copytree(tiny, copy)
    board = copy / "tiny.kicad_pcb"
    before = load(copy)
    pads = {p.number: p for p in before.board.pads if p.ref == "U1"}
    a, b = pads["1"], pads["2"]
    text = board.read_text()
    origin = before.part("U1").placement
    ends = [rotate(p.x - origin.x, p.y - origin.y, -origin.rotation) for p in (a, b)]
    line = " ".join(f"({k} {x} {y})" for k, (x, y) in zip(("start", "end"), ends, strict=True))
    head = text.index("(pad", text.index('"U1"'))
    drawn = f'(fp_line {line} (stroke (width 0.2) (type solid)) (layer "F.Cu"))'
    board.write_text(text[:head] + drawn + text[head:])
    after = load(copy)
    assert ["1", "2"] == after.part("U1").joined[0][:2]
    assert before.part("U1").joined == []


def test_tscircuit_copper_text_is_reported(circuit, tmp_path):
    path = tmp_path / "t.circuit.json"
    path.write_text(json.dumps(json.loads(circuit.read_text()) + [{"type": "pcb_copper_text"}]))
    assert load(path).warnings == ["copper text is not represented"]
    assert load(circuit).warnings == []
