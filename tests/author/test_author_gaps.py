import pytest

from freppy.author.gaps import crowded, find_gaps, read_gaps
from freppy.author.toolkit import _pairs
from freppy.models import Board, Design, Pad, Track

FOOTPRINT = """(footprint "x" {whole}
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
  (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (clearance 0.4))
  (pad "" np_thru_hole circle (at 4 0) (size 1 1) (drill 1) (clearance 1)))"""


def test_the_clearance_of_a_footprint_and_of_its_pads_is_read():
    assert read_gaps(FOOTPRINT.format(whole="(clearance 0.2)")) == {"1": 0.2, "2": 0.4}
    assert read_gaps(FOOTPRINT.format(whole="")) == {"2": 0.4}


def test_an_unknown_footprint_asks_for_nothing():
    assert find_gaps("No_Such:Thing") == {} and find_gaps("bad") == {}


@pytest.mark.parametrize(
    ("net", "gap", "bad"), [("B", 0.16, True), ("B", 0.2, False), ("A", 0.16, False)]
)
def test_copper_too_near_to_such_a_pad_is_an_error(net, gap, bad):
    pads = [Pad(ref="U1", number=n, net=k, x=x, y=0, width=1, height=1, layers=["F.Cu"])
            for n, k, x in (("1", "A", 0), ("2", "C", 1.1))]  # fmt: skip
    y = 0.5 + gap + 0.1
    board = Board(pads=pads[:1] + pads[1:], tracks=[Track(net=net, x1=-3, y1=y, x2=0, y2=y, width=0.2,
                                                          layer="F.Cu")])  # fmt: skip
    design = Design(name="t", format="kicad", source="t", board=board)
    found = crowded(design, {("U1", "1"): 0.2}, _pairs)
    assert [f.rule for f in found] == (["author.own-clearance"] if bad else [])


def test_copper_over_a_pad_that_asks_for_nothing_is_left_to_the_other_checks():
    pad = Pad(ref="C1", number="1", net="A", x=5, y=0, width=1, height=1, layers=["F.Cu"])
    track = Track(net="B", x1=4, y1=0, x2=6, y2=0, width=0.2, layer="F.Cu")
    design = Design(name="t", format="kicad", source="t", board=Board(pads=[pad], tracks=[track]))
    assert crowded(design, {("U1", "1"): 0.2}, _pairs) == []
    assert len(crowded(design, {("C1", "1"): 0.2}, _pairs)) == 1
