import json

import pytest

from freppy.engine.limits import board_limits
from freppy.engine.stubs import cut_stubs
from freppy.models import Board, Design, Machine, Pad, Track, Via

FAB = Machine(name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.1, min_drill=0.3)
MOVED = {("U1", "1"): "A"}


def pad(ref, x, y=0.0, net="A"):
    return Pad(ref=ref, number="1", net=net, x=x, y=y, width=1, height=1, layers=["F.Cu"])


def line(x1, x2, y=0.0, layer="F.Cu", net="A"):
    return Track(net=net, x1=x1, y1=y, x2=x2, y2=y, width=0.2, layer=layer)


def via(x, net="A"):
    return Via(net=net, x=x, y=0, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])


def cut(tracks, vias=(), pads=()):
    board = Board(pads=[pad("U1", 0), *pads], tracks=list(tracks), vias=list(vias))
    before = Design(name="d", format="kicad", source="d", board=board)
    # An edit moves the pad and already lifts the copper that touches it.
    left = [t for t in tracks if t.net != "A" or t.layer != "F.Cu" or t.x1 > 0]
    moved = Board(pads=[pad("U1", 0, net="B"), *pads], tracks=left, vias=list(vias))
    done = cut_stubs(before, before.model_copy(update={"board": moved}), MOVED)
    return [t.x1 for t in done.board.tracks], [v.x for v in done.board.vias]


@pytest.mark.parametrize(
    ("tracks", "vias", "pads", "left"),
    [
        # A stub that ends in a plane goes with its via.
        ([line(0, 2), line(2, 4)], [via(4)], [], ([], [])),
        # Through a via to the other side, up to the next pad.
        ([line(0, 2), line(2, 4, layer="B.Cu")], [via(2)], [pad("R1", 4)], ([], [])),
        # A junction keeps the rest of the net.
        ([line(0, 2), line(2, 4), line(2, 2, y=3), line(2, 6)], [], [], ([2, 2, 2], [])),
        # The stub meets the middle of a longer track.
        ([line(0, 2), Track(net="A", x1=2, y1=-5, x2=2, y2=5, width=0.2, layer="F.Cu")], [], [],
         ([2], [])),
        # Copper that does not touch the pad, or is on another net or layer, stays.
        ([line(3, 5), line(0, 2, net="C"), line(0, 2, layer="B.Cu")], [via(8)], [],
         ([3, 0, 0], [8])),
        # Tracks that go on past another pad of the net serve that pad.
        ([line(0, 2), line(2, 4)], [], [pad("R1", 2)], ([2], [])),
    ],
)  # fmt: skip
def test_only_the_stub_of_the_moved_pin_is_cut(tracks, vias, pads, left):
    assert cut(tracks, vias, pads) == left


def test_new_copper_follows_the_rules_and_sizes_of_the_board(tmp_path):
    classes = [
        {"name": "Default", "clearance": 0.2},
        {"name": "PWR", "clearance": 0.25},
        {"name": "RF", "clearance": 0.6},
    ]
    project = tmp_path / "a.kicad_pro"
    project.write_text(json.dumps({
        "board": {"design_settings": {"rules": {"min_clearance": 0.15}}},
        "net_settings": {
            "classes": classes,
            "netclass_patterns": [{"netclass": "PWR", "pattern": "+3*"}],
            "netclass_assignments": {"ANT": ["RF"]},
        },
    }))  # fmt: skip
    small = Via(net="A", x=0, y=0, size=0.5, drill=0.2)
    board = Board(tracks=[line(0, 1), line(0, 1, net="+3V3")], vias=[via(0), small])
    board.tracks[1].width = 0.4
    design = Design(name="d", format="kicad", source="d", board=board)
    limits = board_limits(design, tmp_path / "a.kicad_sch", FAB, {"+3V3"})
    found = limits.min_gap, limits.min_track, limits.min_drill, limits.min_via_annular
    assert found == pytest.approx((0.25, 0.4, 0.2, 0.15))
    assert board_limits(design, project, FAB, {"ANT"}).min_gap == 0.6
    for text in ("[]", "{", '{"net_settings": 3}', '{"net_settings": {"classes": [1]}}'):
        project.write_text(text)
        assert board_limits(design, project, FAB, {"ANT"}).min_gap == FAB.min_gap
    assert board_limits(design, None, FAB, {"A"}).min_gap == FAB.min_gap
