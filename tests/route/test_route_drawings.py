import numpy as np
import pytest
from route_boards import B, F, make, two_pin

from freppy.machine import get_machine
from freppy.machine.shapes import drawings, segment_distance
from freppy.models import Copper
from freppy.route import route, unrouted

FAB = get_machine("jlcpcb-2layer")
R = two_pin()[0]


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pair(*copper):
    design = make({"R1": (R, 5, 5), "R2": (R, 15, 5)}, {"A": ["R1.2", "R2.1"]}, (20, 10))
    design.board.copper = list(copper)
    return design


def gap(track, loop):
    sides = np.array([(*a, *b) for a, b in zip(loop, loop[1:] + loop[:1], strict=True)])
    ends = np.array([(track.x1, track.y1, track.x2, track.y2)] * len(sides))
    return segment_distance(ends, sides).min() - track.width / 2


@pytest.mark.parametrize("net", [None, "X"])
def test_tracks_keep_off_drawn_copper(net):
    wall = box(9, 1.5, 11, 8.5)
    design = pair(*(Copper(net=net, layer=k, polygon=wall) for k in (F, B)))
    result = route(design, FAB)
    assert result.complete, result.unrouted
    assert min(gap(t, wall) for t in result.design.board.tracks) >= FAB.min_gap - 1e-4
    assert result.design.board.copper == design.board.copper


def test_a_drawing_that_closes_the_way_leaves_the_net_open():
    wall = box(9, 0, 11, 10)
    result = route(pair(*(Copper(layer=k, polygon=wall) for k in (F, B))), FAB)
    assert not result.complete and result.design.board.tracks == []


def test_drawn_copper_of_the_net_joins_its_pads():
    assert unrouted(pair(Copper(net="A", layer=F, polygon=box(5, 4.8, 15, 5.2)))) == []
    half = Copper(net="A", layer=F, polygon=box(5.5, 4.8, 12, 5.2))
    result = route(pair(half), FAB)
    assert result.complete
    assert sum(abs(t.x1 - t.x2) for t in result.design.board.tracks) < 4


def test_drawn_copper_in_a_part_belongs_to_the_pad_it_touches():
    tail = [Copper(ref="R1", layer=F, polygon=box(5.5, 4.8, 8, 5.2)),
            Copper(ref="R1", layer=F, polygon=box(7.9, 4.8, 12, 5.2))]  # fmt: skip
    design = pair(*tail)
    assert {s.net for s in drawings(design)} == {"A"}
    assert route(design, FAB).complete


def test_a_net_tie_can_be_reached_from_both_sides_and_not_crossed():
    tie = ([("1", -0.5, 0, 0.5, 0.5, 0), ("2", 0.5, 0, 0.5, 0.5, 0)], 10, 5)
    placed = {"R1": (R, 4, 5), "NT1": tie, "R2": (R, 16, 5), "R3": (R, 10, 2), "R4": (R, 10, 8)}
    nets = {"A": ["R1.2", "NT1.1"], "B": ["NT1.2", "R2.1"], "C": ["R3.1", "R4.1"]}
    design = make(placed, nets, (20, 10), layers=(F,))
    bridge = box(9.5, 4.75, 10.5, 5.25)
    design.board.copper = [Copper(ref="NT1", layer=F, polygon=bridge)]
    parts = drawings(design)
    assert sorted((s.net, s.box) for s in parts) == [
        ("A", (9.5, 4.75, 10.0, 5.25)), ("B", (10.0, 4.75, 10.5, 5.25)),
    ]  # fmt: skip
    result = route(design, FAB)
    assert result.complete, result.unrouted
    assert all(gap(t, bridge) >= FAB.min_gap - 1e-4 for t in result.design.board.tracks if t.net == "C")
