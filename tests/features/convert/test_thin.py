import pytest

from freppy.features.convert.formats import FORMATS, write
from freppy.features.convert.lands import boundary, distance, land_of, region
from freppy.features.convert.model import Component
from freppy.features.convert.prove import prove
from freppy.features.convert.readers import kicad
from freppy.models import Pad, PartShape

TEXT = [name for name in FORMATS if name != "kicad"]
PEN = """(footprint "PEN" (layer "F.Cu")
  (pad "1" smd custom (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")
    (options (clearance outline) (anchor rect))
    (primitives
      (gr_line (start -0.9 -0.5) (end 0.9 -0.5) (width 0.0001))
      (gr_line (start 0.9 -0.5) (end 0.9 0.5) (width 0.0001))
      (gr_line (start 0.9 0.5) (end -0.9 0.5) (width 0.0001))
      (gr_line (start -0.9 0.5) (end -0.9 -0.5) (width 0.0001))
      (gr_poly (pts (xy -0.9 -0.5) (xy 0.9 -0.5) (xy 0.9 0.5) (xy -0.9 0.5)) (width 0)))))"""


@pytest.mark.parametrize("name", TEXT)
def test_a_needle_between_two_pieces_is_not_taken_for_a_gap(name):
    # The middle piece is 0.0003 mm high, as cuts through a ring can be.
    needle = [(-1, 0), (1, 0), (1, 0.0003)]
    above = [(-1, 0), (1, 0.0003), (1, 1), (-1, 1)]
    below = [(-1, -1), (1, -1), (1, 0), (-1, 0)]
    pad = Pad(ref="", number="1", x=0, y=0, width=2, height=2, polygons=[above, needle, below],
              layers=["F.Cu"])  # fmt: skip
    whole = boundary([region([[(-1, -1), (1, -1), (1, 1), (-1, 1)]])])
    assert distance(land_of(pad).edge, whole) < 1e-6
    part = Component(shape=PartShape(name="P", source="test", pads=[pad]))
    proof = prove(part, write(part, name))
    assert proof.status == "exact", proof


@pytest.mark.parametrize("name", TEXT)
def test_a_pen_of_no_width_is_left_out(name):
    part = kicad.convert("PEN", PEN, "test")
    assert prove(part, write(part, name)).status == "exact"


def test_what_the_pen_filter_drops_is_thinner_than_the_limit():
    part = kicad.convert("PEN", PEN, "test")
    plate = [(-0.9, -0.5), (0.9, -0.5), (0.9, 0.5), (-0.9, 0.5)]
    got = boundary([region([loop]) for loop in part.shape.pads[0].polygons])
    assert distance(got, boundary([region([plate])])) < 0.002
