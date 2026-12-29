import json

import pytest

from freppy.ingest import load
from freppy.ingest.pad_shapes import polygon_anchor, read_pad
from freppy.ingest.sexpr import parse


def _read(kind, shape, rest, at="0 0"):
    return read_pad(parse(f'(pad "1" {kind} {shape} (at {at}) (size 2 1) {rest} (layers "F.Cu"))'))


def _area(loop):
    pairs = zip(loop, loop[1:] + loop[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


def test_corner_radius():
    assert _read("smd", "rect", "").corner == 0
    assert _read("smd", "oval", "").corner == 0.5
    assert _read("smd", "roundrect", "(roundrect_rratio 0.25)").corner == 0.25


def test_chamfer_and_trapezoid_become_polygons():
    pad = _read("smd", "roundrect", "(roundrect_rratio 0) (chamfer_ratio 0.2) (chamfer top_left)")
    assert _area(pad.polygons[0]) == pytest.approx(2 - 0.2 * 0.2 / 2)
    assert (-1, -0.5) not in pad.polygons[0] and (1, -0.5) in pad.polygons[0]
    pad = _read("smd", "roundrect", "(roundrect_rratio 0.5) (chamfer_ratio 0) (chamfer top_left)")
    assert (-1, -0.5) in pad.polygons[0] and (1, -0.5) not in pad.polygons[0]
    pad = _read("smd", "trapezoid", "(rect_delta 0 0.5)")
    widths = sorted({abs(x) for x, _ in pad.polygons[0]})
    assert widths == [0.75, 1.25]


def test_custom_primitives_with_a_pen_and_a_ring():
    pad = _read(
        "smd",
        "custom",
        "(options (anchor circle)) (primitives (gr_line (start 0 0) (end 4 0)"
        " (width 0.4)) (gr_circle (center 0 0) (end 3 0) (width 0.2) (fill none)))",
    )
    assert (pad.width, pad.height, pad.corner) == (2, 2, 1)
    anchor, line, *ring = pad.polygons
    assert _area(anchor) == pytest.approx(3.1416, rel=0.01)
    assert max(x for x, _ in line) == pytest.approx(4.2)
    assert sum(map(_area, ring)) == pytest.approx(3.1416 * (3.1**2 - 2.9**2), rel=0.01)


def test_rotated_pad_with_an_offset_hole():
    pad = _read("thru_hole", "rect", "(drill oval 0.4 0.8 (offset 0.5 0))", at="10 10 90")
    assert (pad.x, pad.y) == (10, 9.5)
    assert (pad.drill, pad.drill_height, pad.drill_offset) == (0.4, 0.8, (-0.5, 0))


def test_surface_pad_has_no_drill_and_no_area_means_no_pad():
    assert _read("smd", "rect", "(drill 0.5)").drill is None
    assert read_pad(parse('(pad "1" smd rect (at 0 0) (size 0 0) (layers "F.Cu"))')) is None


def test_polygon_anchor_is_inside_an_l_shape():
    x, y = polygon_anchor([(0, 0), (10, 0), (10, 1), (1, 1), (1, 10), (0, 10)])
    assert (0 < x < 1 and 0 < y < 10) or (0 < y < 1 and 0 < x < 10)
    assert polygon_anchor([(0, 0), (4, 0), (4, 2), (0, 2)]) == (2, 1)


def test_circuit_json_shapes(tmp_path):
    outline = [{"x": x, "y": y} for x, y in ((-1, -1), (3, -1), (3, 1), (-1, 1))]
    pads = [
        {"type": "pcb_smtpad", "shape": "rect", "x": 0, "y": 0, "width": 2, "height": 1,
         "corner_radius": 0.2, "layer": "top"},
        {"type": "pcb_smtpad", "shape": "polygon", "points": outline, "layer": "top"},
        {"type": "pcb_plated_hole", "shape": "hole_with_polygon_pad", "hole_shape": "circle",
         "x": 5, "y": 5, "hole_diameter": 0.5, "pad_outline": outline,
         "hole_offset_x": 0, "hole_offset_y": 0.5, "layers": ["top", "bottom"]},
        {"type": "pcb_plated_hole", "shape": "rotated_pill_hole_with_rect_pad", "x": 0, "y": 0,
         "hole_width": 1, "hole_height": 0.4, "hole_ccw_rotation": 90, "rect_ccw_rotation": 90,
         "rect_pad_width": 2, "rect_pad_height": 1, "hole_offset_x": 0, "hole_offset_y": 0.3,
         "layers": ["top", "bottom"]},
        {"type": "pcb_hole", "hole_shape": "pill", "x": 0, "y": 0,
         "hole_width": 1, "hole_height": 2},
    ]  # fmt: skip
    path = tmp_path / "circuit.json"
    path.write_text(json.dumps(pads))
    rect, polygon, holed, pill, bare = load(path).board.pads
    assert rect.corner == 0.2
    assert (polygon.x, polygon.y, polygon.polygons[0][0]) == (1, 0, (-2, 1))
    assert (holed.x, holed.y, holed.drill_offset) == (6, -5, (-1, -0.5))
    assert (pill.drill, pill.drill_height, pill.drill_offset) == (1, 0.4, (0.3, 0))
    assert (bare.drill, bare.drill_height, bare.plated) == (1, 2, False)
