import math

import pytest
from route_boards import B, F, make, two_pin

from freppy.ingest import NEEDS_REFILLING
from freppy.machine import get_machine
from freppy.models import Track, Via, Zone
from freppy.route import route, unrouted

FAB = get_machine("jlcpcb-2layer")
R = two_pin()[0]
PLANE = "In1.Cu"


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def on_a_plane(cut=()):
    """Six parts whose GND pads reach an inner plane by a short track and a via each."""
    placed = {f"R{i}": (R, 5 + 6 * (i % 3), 5 + 8 * (i // 3)) for i in range(6)}
    design = make(placed, {"GND": [f"R{i}.2" for i in range(6)]}, (24, 20), layers=(F, PLANE, B))
    board = design.board
    for i in range(6):
        if i in cut:
            continue
        pad = next(p for p in board.pads if p.ref == f"R{i}" and p.number == "2")
        board.tracks.append(
            Track(net="GND", x1=pad.x, y1=pad.y, x2=pad.x, y2=pad.y + 1.5, width=0.3, layer=F)
        )
        board.vias.append(
            Via(net="GND", x=pad.x, y=pad.y + 1.5, size=0.6, drill=0.3, layers=[F, B])
        )
    border = box(1, 1, 23, 19)
    board.zones = [Zone(net="GND", layers=[PLANE], polygon=border, filled={PLANE: [border]})]
    return design


def test_a_plane_counts_as_a_connection():
    design = on_a_plane(cut=[4])
    assert len(unrouted(design)) == 1
    result = route(design, FAB, nets=["GND"])
    assert result.complete, result.unrouted
    # The pad goes down to the plane right beside itself, not across to another part.
    new = result.design.board.tracks[5:]
    assert sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in new) < 2
    assert len(result.design.board.vias) == 6
    # Copper of the same net leaves the plane as it was.
    assert result.design.board.zones == design.board.zones
    assert unrouted(result.design) == [] and result.design.warnings == []


def test_a_pour_on_a_routing_layer_can_be_reached_anywhere():
    design = make({"R1": (R, 4, 5), "R2": (R, 30, 5)}, {"GND": ["R1.2", "R2.1"]}, (40, 10))
    border = box(7, 1, 34, 9)
    design.board.zones = [Zone(net="GND", layers=[F], polygon=border, filled={F: [border]})]
    assert len(unrouted(design)) == 1
    result = route(design, FAB, nets=["GND"])
    assert result.complete
    assert sum(abs(t.x1 - t.x2) for t in result.design.board.tracks) < 4


def test_other_nets_still_make_a_pour_stale():
    design = on_a_plane()
    design.board.pads[0].net = design.board.pads[10].net = "S"
    design.board.tracks.append(Track(net="W", x1=0.6, y1=9, x2=23.4, y2=9, width=0.2, layer=F))
    result = route(design, FAB, nets=["S"])
    assert result.complete and result.design.board.vias[6:]
    assert result.design.board.zones[0].filled == {}
    assert result.design.warnings == [f"{NEEDS_REFILLING} net GND"]


@pytest.mark.parametrize("nets", [None, ["GND"]])
@pytest.mark.parametrize("shift", [0.0, 0.03, 0.057])
def test_close_pads_are_joined_straight_from_the_pad_centre(nets, shift):
    # At this pitch a 0.2 mm track fits only within 0.02 mm of the middle of its pad.
    row = [(str(i), (i - 2) * 0.4976, 0, 0.254, 0.762, 0) for i in range(1, 4)]
    middle = ("9", 0, -1.9177, 2.7432, 2.7432, 0)
    placed = {"U1": ([*row, middle], 6 + shift, 6)}
    design = make(placed, {"A": ["U1.1"], "GND": ["U1.2", "U1.9"], "B": ["U1.3"]}, (12, 12))
    machine = FAB.model_copy(update={"min_track": 0.2, "min_gap": 0.25})
    result = route(design, machine, nets=nets)
    assert result.unrouted == [] and len(result.design.board.tracks) == 1
    # The pads themselves are too close for this machine, which only a full reroute reports.
    assert result.complete == (nets is not None)
    assert {f.rule for f in result.findings} == (
        set() if nets else {"machine.gap", "route.hopeless"}
    )


def test_a_straight_link_is_not_forced_through_other_copper():
    pads = [("1", 0, 0, 1, 1, 0), ("2", 1.4, 0, 1, 1, 0)]
    design = make({"U1": (pads, 5, 5)}, {"A": ["U1.1", "U1.2"]}, (12, 10))
    design.board.tracks = [
        Track(net="X", x1=5.7, y1=3, x2=5.7, y2=7, width=0.1, layer=F),
    ]
    result = route(design, FAB)
    assert result.complete
    assert not [t for t in result.design.board.tracks[1:]
                if t.layer == F and min(t.x1, t.x2) < 5.7 < max(t.x1, t.x2)
                and 3 < (t.y1 + t.y2) / 2 < 7]  # fmt: skip


def test_a_plane_is_reached_beside_a_plane_of_another_net():
    design = on_a_plane(cut=[1, 4])
    board = design.board
    board.layers = [F, PLANE, "In2.Cu", B]
    border = board.zones[0].polygon
    board.zones.append(Zone(net="VCC", layers=["In2.Cu"], polygon=border, filled={"In2.Cu": [border]}))
    result = route(design, FAB, nets=["GND"])
    assert result.complete and len(result.design.board.vias) == 6
    ground, power = result.design.board.zones
    assert ground.filled and power.filled == {}
    assert result.design.warnings == [f"{NEEDS_REFILLING} net VCC"]


def test_no_via_lands_in_a_gap_of_the_plane():
    design = on_a_plane(cut=[4])
    # The saved copper leaves out the whole neighbourhood of R4.
    left, right = box(1, 1, 7, 19), box(16, 1, 23, 19)
    design.board.zones[0].filled = {PLANE: [left, right]}
    design.board.tracks.append(Track(net="GND", x1=5.95, y1=6.5, x2=17.95, y2=6.5, width=0.3, layer=B))
    result = route(design, FAB, nets=["GND"])
    assert result.complete, result.unrouted
    assert all(not 7 < v.x < 16 for v in result.design.board.vias[5:] if v.y > 9)
