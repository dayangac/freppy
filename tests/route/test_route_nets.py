import itertools
import math

import pytest
from route_boards import B, F, generated, make, two_pin

from freppy.ingest import NEEDS_REFILLING
from freppy.machine import get_machine
from freppy.models import Track, Via, Zone
from freppy.route import route, unrouted

FAB = get_machine("generic-fab")
R = two_pin()[0]


def copper(design, skip=()):
    return [
        [c.model_dump_json() for c in items if c.net not in skip]
        for items in (design.board.tracks, design.board.vias, design.board.pads)
    ]


def ripped(design, nets):
    out = design.model_copy(deep=True)
    out.board.tracks = [t for t in out.board.tracks if t.net not in nets]
    out.board.vias = [v for v in out.board.vias if v.net not in nets]
    return out


def two_nets(**more):
    placed = {"R1": (R, 5, 5), "R2": (R, 12, 5), "R3": (R, 5, 9), "R4": (R, 12, 9)}
    return make(placed, {"A": ["R1.2", "R2.1"], "B": ["R3.2", "R4.1"]}, (18, 14), **more)


@pytest.mark.parametrize("nets", [["GND"], ["N1", "N3"]])
def test_a_ripped_net_is_put_back_and_nothing_else_moves(nets):
    done = route(generated(10), FAB)
    assert done.complete
    board = ripped(done.design, nets)
    result = route(board, FAB, nets=nets)
    assert result.complete, result.unrouted
    assert unrouted(result.design) == []
    assert copper(result.design, nets) == copper(done.design, nets)
    kept = len(board.board.tracks)
    assert result.design.board.tracks[:kept] == board.board.tracks
    assert {t.net for t in result.design.board.tracks[kept:]} <= set(nets)


def test_other_open_nets_are_left_open_and_do_not_count():
    result = route(two_nets(), FAB, nets=["A"])
    assert result.complete and result.unrouted == [] and result.findings == []
    assert {t.net for t in result.design.board.tracks} == {"A"}
    assert [n for n, _, _ in unrouted(result.design)] == ["B"]


def test_failed_nets_are_named():
    design = two_nets()
    ring = [(3, 3), (8, 3), (8, 7), (3, 7), (3, 3)]
    for layer in (F, B):
        design.board.tracks += [
            Track(net="WALL", x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.3, layer=layer)
            for a, b in itertools.pairwise(ring)
        ]
    result = route(design, FAB, nets={"A", "B"}, timeout=20)
    assert not result.complete
    assert {n for n, _, _ in result.unrouted} == {"A"}
    failed = [f for f in result.findings if f.rule == "route.unrouted"]
    assert [f.locations[0].net for f in failed] == ["A"]
    assert {t.net for t in result.design.board.tracks[8:]} == {"B"}


def test_faults_already_on_the_board_do_not_fail_the_named_nets():
    design = two_nets()
    design.board.tracks += [
        Track(net=n, x1=2, y1=y, x2=6, y2=y, width=0.2, layer=B) for n, y in (("X", 12), ("Y", 12.2))
    ]
    assert route(design, FAB, nets=["A"]).complete
    whole = route(design, FAB)
    assert not whole.complete and "machine.gap" in {f.rule for f in whole.findings}


def test_nets_with_nothing_to_join():
    design = two_nets()
    before = design.model_dump_json()
    for nets in ([], ["GONE"]):
        result = route(design, FAB, nets=nets)
        assert result.complete and result.design.model_dump_json() == before
    with pytest.raises(TypeError):
        route(design, FAB, nets="A")


def test_a_named_net_far_from_the_rest_uses_a_fine_grid():
    placed = {"R1": (R, 5, 5), "R2": (R, 12, 5), "R3": (R, 230, 230)}
    design = make(placed, {"A": ["R1.2", "R2.1"]}, (240, 240))
    # Only a 0.46 mm slot is left, which the grid of the whole board steps over.
    for y1, y2 in ((0, 4.73), (5.27, 240)):
        design.board.tracks += [
            Track(net="X", x1=8.4, y1=y1, x2=8.4, y2=y2, width=0.08, layer=k) for k in (F, B)
        ]
    machine = get_machine("jlcpcb-2layer")
    assert route(design, machine, nets=["A"], timeout=30).complete


def test_new_copper_in_a_pour_asks_for_a_refill():
    design = two_nets()
    near = [(7, 2), (10, 2), (10, 7), (7, 7)]
    far = [(1, 11), (4, 11), (4, 13), (1, 13)]
    design.board.zones = [
        Zone(net="GND", layers=[F, B], polygon=near, filled={F: [near], B: [near]}),
        Zone(net="VCC", layers=[F], polygon=far, filled={F: [far]}),
        Zone(layers=[B], polygon=far, keepout=True),
    ]
    result = route(design, FAB, nets=["A"])
    assert result.complete
    zones = result.design.board.zones
    assert zones[0].filled == {} and zones[1].filled == {F: [far]}
    assert result.design.warnings == [f"{NEEDS_REFILLING} net GND"]
    assert {f.rule for f in result.findings} == {"route.refill"}
    assert design.board.zones[0].filled and design.warnings == []


def hole_gaps(design):
    """Smallest copper-to-hole distance between nets, worked out by hand."""
    board = design.board
    holes = [(v.net, v.x, v.y, v.drill / 2) for v in board.vias]
    holes += [(p.net, p.x, p.y, p.drill / 2) for p in board.pads if p.drill]
    best = math.inf
    for net, x, y, r in holes:
        for t in board.tracks:
            if t.net == net:
                continue
            dx, dy = t.x2 - t.x1, t.y2 - t.y1
            k = max(0, min(1, ((x - t.x1) * dx + (y - t.y1) * dy) / (dx * dx + dy * dy)))
            best = min(best, math.hypot(x - t.x1 - k * dx, y - t.y1 - k * dy) - r - t.width / 2)
    return best


@pytest.mark.parametrize(("limit", "wanted"), [(None, 0.25), (0.4, 0.4)])
def test_tracks_keep_off_a_hole_with_a_thin_ring(limit, wanted):
    machine = get_machine("jlcpcb-2layer").model_copy(
        update={"min_hole_gap": limit, "min_annular": 0.01}
    )
    placed = {"R1": (R, 5, 5), "R2": (R, 12, 5), "J1": ([("1", 0, 0, 1.02, 1.02, 1.0)], 8.5, 4.845)}
    design = make(placed, {"A": ["R1.2", "R2.1"]}, (17, 12))
    # The short way, above the pin, has room for the copper gap but not for the hole gap.
    design.board.tracks = [
        Track(net="X", x1=x1, y1=y1, x2=x2, y2=y2, width=0.1, layer=k)
        for k in (F, B)
        for x1, y1, x2, y2 in ((1, 3.615, 16, 3.615), (8.5, 6, 8.5, 10))
    ]
    result = route(design, machine)
    assert result.complete
    assert hole_gaps(result.design) >= wanted - 1e-4


@pytest.mark.parametrize("limit", [None, 0.35])
def test_new_vias_keep_their_holes_off_other_nets(limit):
    machine = get_machine("jlcpcb-2layer").model_copy(update={"min_hole_gap": limit})
    result = route(generated(10, wires=4), machine)
    assert result.complete and result.design.board.vias
    assert hole_gaps(result.design) >= (limit or 0.25) - 1e-4


def test_hole_gap_is_judged_apart_from_the_router():
    from freppy.route import verify

    design = make({"R1": (R, 5, 5)}, {}, (17, 10))
    design.board.vias = [Via(net="A", x=10, y=5, size=0.5, drill=0.3, layers=[F, B])]
    design.board.tracks = [Track(net="B", x1=10.45, y1=2, x2=10.45, y2=8, width=0.2, layer=B)]
    machine = get_machine("jlcpcb-2layer")
    known = machine.model_copy(update={"min_hole_gap": 0.25})
    done, _, found = verify(design, known)
    assert not done and [(f.rule, f.severity) for f in found] == [("machine.hole_gap", "error")]
    # Nobody published this one, so it is KiCad's default and only a warning.
    done, _, found = verify(design, machine.model_copy(update={"min_hole_gap": None}))
    assert done and [(f.rule, f.severity) for f in found] == [("machine.hole_gap", "warning")]
    assert "KiCad" in found[0].detail
