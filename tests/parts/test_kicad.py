from __future__ import annotations

import math

import pytest

from freppy.frep import Polygon, Union
from freppy.parts import PartError, load_part
from freppy.parts.kicad import pad_loops, parse_footprint
from freppy.parts.outline import area

COURTYARD = '(fp_rect (start -2 -1) (end 2 1) (stroke (width 0.05)) (fill no) (layer "F.CrtYd"))'


def shape(*items: str, courtyard: str = COURTYARD):
    text = f'(footprint "X" (version 20241229) (layer "F.Cu") {courtyard} {" ".join(items)})'
    return parse_footprint(text, "X", "test")


def pad(text: str):
    found = shape(text)
    assert not found.warnings
    return found.pads[0]


def copper(p) -> Union:
    return Union(tuple(Polygon((tuple(loop),)) for loop in pad_loops(p)))


def test_roundrect_radius_comes_from_the_shorter_side():
    p = pad('(pad "1" smd roundrect (at 1 2 90) (size 3 1) (layers "F.Cu" "F.Mask")'
            " (roundrect_rratio 0.25))")  # fmt: skip
    assert (p.x, p.y, p.width, p.height, p.rotation, p.corner) == (1, 2, 3, 1, 90, 0.25)
    assert p.plated and p.drill is None and not p.polygons


def test_oval_and_circle():
    oval = pad('(pad "1" smd oval (at 0 0) (size 3 1) (layers "F.Cu"))')
    circle = pad('(pad "1" smd circle (at 0 0) (size 3 1) (layers "F.Cu"))')
    assert oval.corner == 0.5
    assert (circle.width, circle.height, circle.corner) == (3, 3, 1.5)


def test_slot_keeps_both_sizes():
    p = pad('(pad "1" thru_hole oval (at 0 0) (size 2 3) (drill oval 1 2) (layers "*.Cu"))')
    assert (p.drill, p.drill_height) == (1, 2)


def test_offset_moves_the_copper_and_not_the_hole():
    p = pad('(pad "1" thru_hole rect (at 1 1 90) (size 2 1) (drill 0.5 (offset 0.5 0))'
            ' (layers "*.Cu" "*.Mask"))')  # fmt: skip
    # Pad +x points up on screen after a quarter turn.
    assert (p.x, p.y) == (1, 0.5)
    assert p.drill_offset == (-0.5, 0)


def test_unplated_hole():
    p = pad('(pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Cu" "*.Mask"))')
    assert p.number == "" and not p.plated and p.drill == 3


def test_paste_only_pad_has_no_copper_layer():
    assert pad('(pad "" smd rect (at 0 0) (size 1 1) (layers "F.Paste"))').layers == ["F.Paste"]


def test_trapezoid_and_chamfer_become_polygons():
    trapezoid = pad('(pad "1" smd trapezoid (at 0 0) (size 2 2) (rect_delta 0 1) (layers "F.Cu"))')
    assert area(trapezoid.polygons[0]) == pytest.approx(4)
    widths = sorted({abs(x) for x, _ in trapezoid.polygons[0]})
    assert widths == [0.5, 1.5]
    chamfer = pad('(pad "1" smd roundrect (at 0 0) (size 2 2) (layers "F.Cu") (roundrect_rratio 0)'
                  " (chamfer_ratio 0.25) (chamfer top_left))")  # fmt: skip
    assert area(chamfer.polygons[0]) == pytest.approx(4 - 0.125)
    field = copper(chamfer)
    assert field.distance(-0.9, -0.9) > 0
    assert field.distance(0.9, -0.9) < 0


def test_a_listed_corner_stays_square_without_a_chamfer():
    p = pad('(pad "1" smd roundrect (at 0 0) (size 2 2) (layers "F.Cu") (roundrect_rratio 0.25)'
            " (chamfer_ratio 0) (chamfer top_left))")  # fmt: skip
    field = copper(p)
    assert field.distance(-0.98, -0.98) < 0
    assert field.distance(0.98, -0.98) > 0


def test_custom_pad_is_the_union_of_anchor_and_primitives():
    p = pad(
        '(pad "1" smd custom (at 10 0 180) (size 1 1) (layers "F.Cu")'
        " (options (clearance outline) (anchor circle)) (primitives"
        " (gr_poly (pts (xy 0 -0.2) (xy 3 -0.2) (xy 3 0.2) (xy 0 0.2)) (width 0) (fill yes))"
        " (gr_line (start 0 0) (end 0 2) (width 0.4))"
        " (gr_circle (center 0 -3) (end 1 -3) (width 0.2) (fill no))))"
    )
    field = copper(p)
    assert (p.x, p.y) == (10, 0)
    assert field.distance(7.2, 0) < 0
    assert field.distance(12.8, 0) > 0
    assert field.distance(10, -2.1) < 0
    assert field.distance(10, 3) > 0.8
    assert field.distance(11, 3) == pytest.approx(-0.1, abs=0.01)


def test_custom_arc_primitive():
    p = pad(
        '(pad "1" smd custom (at 0 0) (size 0.2 0.2) (layers "F.Cu") (primitives'
        " (gr_arc (start 2 0) (mid 0 2) (end -2 0) (width 0.2))))"
    )
    field = copper(p)
    at = 2 / math.sqrt(2)
    assert field.distance(at, at) < 0
    assert field.distance(at, -at) > 1


def test_old_module_syntax():
    text = """(module OLD (layer F.Cu) (tedit 0)
      (fp_line (start -1 -1) (end 1 -1) (layer F.CrtYd) (width 0.05))
      (fp_line (start 1 -1) (end 1 1) (layer F.CrtYd) (width 0.05))
      (fp_line (start 1 1) (end -1 1) (layer F.CrtYd) (width 0.05))
      (fp_line (start -1 1) (end -1 -1) (layer F.CrtYd) (width 0.05))
      (pad 1 smd rect (at 0 0) (size 1 1) (layers F.Cu F.Paste F.Mask)))"""
    found = parse_footprint(text, "OLD", "test")
    assert found.pads[0].number == "1"
    assert area(found.courtyard) == pytest.approx(4)
    assert not found.warnings


def test_missing_and_open_courtyards_are_reported():
    one = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'
    assert "no courtyard" in shape(one, courtyard="").warnings[0]
    line = '(fp_line (start 0 0) (end 2 2) (layer "F.CrtYd"))'
    more = '(fp_line (start 2 2) (end 4 0) (layer "F.CrtYd"))'
    assert "not closed" in shape(one, courtyard=line + more).warnings[0]


def test_what_is_not_converted_is_reported():
    found = shape(
        '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (property pad_prop_castellated))',
        '(fp_line (start 0 0) (end 1 1) (layer "F.Cu"))',
        '(fp_line (start 0 0) (end 1 1) (layer "Edge.Cuts"))',
        '(zone (net 0) (layers "F.Cu"))',
    )
    text = " ".join(found.warnings)
    for word in ("copper drawings", "outline drawings", "keep-out", "castellated"):
        assert word in text


@pytest.mark.parametrize(
    "text",
    [
        "",
        "(footprint",
        "(kicad_pcb)",
        '(footprint "X" (pad "1" smd rect (at 0 0) (layers "F.Cu")))',
        '(footprint "X" (pad "1" smd rect (at 0 0) (size nan 1) (layers "F.Cu")))',
        '(footprint "X" (pad "1" smd rect (at 1e9 0) (size 1 1) (layers "F.Cu")))',
        '(footprint "X" (pad "1" thru_hole rect (at 0 0) (size 1 1) (layers "*.Cu")))',
    ],
)
def test_bad_files_are_refused(text):
    with pytest.raises(PartError):
        parse_footprint(text, "X", "test")


def test_loads_a_file_and_does_not_share_the_cached_copy(tmp_path):
    path = tmp_path / "A.kicad_mod"
    path.write_text('(footprint "A" (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))')
    first = load_part(path)
    first.pads.clear()
    assert first.name == "A" and len(load_part(path).pads) == 1


@pytest.mark.parametrize(
    "source", ["nowhere.kicad_mod", "No_Library:Nothing", "legacy:Nothing", "nothing", "../a:b", "a:../b"]
)
def test_unknown_sources(source):
    with pytest.raises(PartError):
        load_part(source)
