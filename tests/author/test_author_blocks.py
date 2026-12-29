import pytest

from freppy.author.blocks import BlockPort, PlacedBlock, only_in_one

BLOCK = PlacedBlock(
    ref="B1", block="x", title="x", refs={"U": "U1", "R": "R1"},
    ports={"VOUT": BlockPort(kind="supplies", about="out", pins=[("U1", "1")])},
    nets={"B1_FB": [("U1", "2"), ("R1", "1")]}, unused=[("U1", "4")],
)  # fmt: skip


@pytest.mark.parametrize(
    ("places", "inner"),
    [
        ([("U1", "2", None)], True),
        ([("U1", "4", None), (None, None, "B1_FB")], True),
        ([("U1", None, None)], True),
        ([("U1", "1", None)], False),
        ([("U1", "2", None), (None, None, "+3V3")], False),
        ([("U1", "2", None), ("J1", "1", None)], False),
        ([], False),
    ],
)
def test_only_faults_the_netlist_cannot_reach_count_as_inside_a_block(places, inner):
    assert only_in_one([BLOCK], places) is inner
