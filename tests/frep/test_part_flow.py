import math

import pytest

from freppy.export import write_kicad_pcb
from freppy.frep import BoardProgram, from_design, solve
from freppy.ingest import load
from freppy.parts.kicad import parse_footprint

FOOTPRINT = """(footprint "mixed" (version 20240108) (generator "test") (layer "F.Cu")
  (property "Reference" "REF**" (at 0 0) (layer "F.SilkS"))
  (property "Value" "mixed" (at 0 0) (layer "F.Fab"))
  (fp_rect (start -4 -3) (end 4 3) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))
  (pad "1" thru_hole oval (at -2.5 0 90) (size 2.4 1.4) (drill oval 1.4 0.7 (offset 0.3 0))
    (layers "*.Cu" "*.Mask"))
  (pad "2" smd roundrect (at 0 1 30) (size 1.2 0.8) (layers "F.Cu" "F.Paste" "F.Mask")
    (roundrect_rratio 0.25))
  (pad "3" smd custom (at 1.5 -1.5) (size 0.4 0.4) (layers "F.Cu" "F.Mask")
    (options (clearance outline) (anchor circle))
    (primitives (gr_poly (pts (xy -0.2 -0.2) (xy 1.2 -0.2) (xy 1.2 0.3) (xy -0.2 0.9))
      (width 0) (fill yes))))
  (pad "" np_thru_hole circle (at 2.5 1.5) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
)"""
COPIED = (
    "x", "y", "width", "height", "rotation", "shape", "corner", "drill", "drill_height",
    "drill_offset", "plated", "polygons",
)  # fmt: skip


@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("rotation", [0, 90, 217])
def test_library_pads_reach_the_exported_board_unchanged(side, rotation, tmp_path):
    shape = parse_footprint(FOOTPRINT, "mixed", "test")
    assert [bool(p.polygons) for p in shape.pads] == [False, False, True, False]
    pads = [{"pin": p.number} | {k: getattr(p, k) for k in COPIED} for p in shape.pads]
    program = BoardProgram.model_validate({
        "outline": {"width": 30, "height": 20},
        "parts": [{"ref": "U1", "pads": pads, "courtyard": shape.courtyard}],
        "nets": {"A": ["U1.1"], "B": ["U1.2"], "C": ["U1.3"]},
        "constraints": [
            {"kind": "fixed", "part": "U1", "x": 15, "y": 10, "rotation": rotation},
            {"kind": "side", "part": "U1", "side": side},
        ],
    })  # fmt: skip
    design = solve(program)
    assert [p.number for p in design.parts[0].pins] == ["1", "2", "3"]

    flip = -1 if side == "bottom" else 1
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    for ours, theirs in zip(design.board.pads, shape.pads, strict=True):
        x, y = theirs.x, flip * theirs.y
        assert (ours.x, ours.y) == pytest.approx((15 + c * x + s * y, 10 - s * x + c * y), abs=1e-5)
        assert (ours.rotation - rotation - flip * theirs.rotation) % 360 == pytest.approx(0)
        assert (ours.width, ours.height, ours.shape) == (theirs.width, theirs.height, theirs.shape)
        assert (ours.corner, ours.drill, ours.plated) == (
            theirs.corner,
            theirs.drill,
            theirs.plated,
        )
        assert ours.drill_height == theirs.drill_height
        assert ours.drill_offset == (theirs.drill_offset[0], flip * theirs.drill_offset[1])
        loops = [[(px, flip * py) for px, py in loop] for loop in theirs.polygons]
        assert ours.polygons == loops

    path = tmp_path / "out.kicad_pcb"
    write_kicad_pcb(design, path)
    before, after = from_design(design), from_design(load(path))
    assert [c.layers for c in before.copper] == [c.layers for c in after.copper]
    for one, two in zip(before.copper, after.copper, strict=True):
        assert one.node.bounds() == pytest.approx(two.node.bounds(), abs=2e-3)
    assert [d.plated for d in before.drills] == [d.plated for d in after.drills] == [True, False]
    for one, two in zip(before.drills, after.drills, strict=True):
        assert one.node.bounds() == pytest.approx(two.node.bounds(), abs=2e-3)
