import itertools
import math
import time

import pytest
from route_boards import B, F, generated, header, make, smd, two_pin

from freppy.machine import check_machine, get_machine
from freppy.models import Design, Pad, Track, Via, Zone
from freppy.route import route, unrouted, verify

FAB = get_machine("generic-fab")
MILL = get_machine("mill-1-64")
R = two_pin()[0]


def pair(x=12.0, y=5.0, size=(20, 10), **more) -> Design:
    return make({"R1": (R, 5, 5), "R2": (R, x, y)}, {"A": ["R1.2", "R2.1"]}, size, **more)


def spoke(count, layers=(F, B)) -> Design:
    """Two rows wired in opposite order, so every net crosses every other."""
    placed = {"J1": (header(count)[0], 3, 10), "J2": (header(count)[0], 17, 10)}
    nets = {f"N{i}": [f"J1.{i}", f"J2.{count + 1 - i}"] for i in range(1, count + 1)}
    return make(placed, nets, (20, 20), layers=layers)


def clean(result, machine=FAB):
    assert result.complete, result.unrouted
    assert unrouted(result.design) == []
    assert check_machine(result.design, machine) == []


@pytest.mark.parametrize("count", [2, 5, 10, 20])
def test_generated_boards_route_completely(count):
    clean(route(generated(count), FAB))


def test_forty_parts():
    clean(route(generated(40), FAB, timeout=120))


@pytest.mark.parametrize("name", ["jlcpcb-2layer", "pcbway-2layer", "oshpark-2layer"])
def test_each_fab_gets_a_board_it_can_make(name):
    machine = get_machine(name)
    clean(route(generated(8, seed=2), machine), machine)


def test_mill_uses_one_layer_no_vias_and_wide_tracks():
    result = route(generated(3), MILL)
    clean(result, MILL)
    board = result.design.board
    assert not board.vias and {t.layer for t in board.tracks} == {F}
    assert min(t.width for t in board.tracks) >= MILL.min_track


def test_through_hole_board_on_one_layer_uses_the_back():
    placed = {"J1": (header(3)[0], 3, 6), "J2": (header(3)[0], 12, 6)}
    design = make(placed, {"A": ["J1.1", "J2.1"], "B": ["J1.2", "J2.2"]}, (16, 12))
    result = route(design, MILL)
    clean(result, MILL)
    assert {t.layer for t in result.design.board.tracks} == {B}


def test_source_design_is_untouched():
    design = generated(5)
    before = design.model_dump_json()
    route(design, FAB)
    assert design.model_dump_json() == before


def test_same_seed_same_board():
    a, b = (route(generated(10), FAB, seed=3).design.model_dump_json() for _ in range(2))
    assert a == b


def test_crossing_nets_need_two_layers():
    clean(route(spoke(4), FAB))
    result = route(spoke(4), MILL)
    assert not result.complete
    # Two of the four can go round the ends of the rows at best.
    assert 1 <= len(result.unrouted) <= 3
    rules = [f.rule for f in result.findings]
    assert sorted(rules) == ["route.jumpers", *["route.unrouted"] * len(result.unrouted)]
    for net, a, b in result.unrouted:
        assert {f"{a.ref}.{a.pin}", f"{b.ref}.{b.pin}"} == {
            f"{n.ref}.{n.pin}" for n in result.design.net(net).nodes
        }  # fmt: skip


def test_walled_in_pad_is_reported_not_forced():
    design = pair()
    ring = [(3, 3), (8, 3), (8, 7), (3, 7), (3, 3)]
    for layer in (F, B):
        design.board.tracks += [
            Track(net="WALL", x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.3, layer=layer)
            for a, b in itertools.pairwise(ring)
        ]
    result = route(design, FAB, timeout=20)
    assert not result.complete
    assert [(n, a.ref, b.ref) for n, a, b in result.unrouted] == [("A", "R1", "R2")]
    assert len(result.design.board.tracks) == 8


def test_overlapping_parts_are_never_complete():
    design = make({"R1": (R, 5, 5), "R2": (R, 5.5, 5)}, {"A": ["R1.1", "R2.2"]}, (12, 10))
    result = route(design, FAB, timeout=5)
    assert not result.complete
    assert "machine.gap" in {f.rule for f in result.findings}


def test_timeout_is_kept_and_partial_work_is_legal():
    began = time.monotonic()
    result = route(generated(40, wires=4), FAB, timeout=1.5)
    assert time.monotonic() - began < 15
    assert result.complete == (not result.unrouted)
    assert not [f for f in check_machine(result.design, FAB) if f.rule == "machine.gap"]


def test_zero_timeout_routes_nothing():
    result = route(pair(), FAB, timeout=0)
    assert not result.complete and not result.design.board.tracks


def test_existing_copper_is_kept_and_used():
    design = pair(x=15)
    kept = Track(net="A", x1=8, y1=5, x2=12, y2=5, width=0.4, layer=F)
    design.board.tracks.append(kept)
    result = route(design, FAB)
    clean(result)
    assert result.design.board.tracks[0] == kept
    new = result.design.board.tracks[1:]
    assert sum(math.dist((t.x1, t.y1), (t.x2, t.y2)) for t in new) < 6


def test_foreign_track_and_via_are_avoided():
    design = pair()
    design.board.tracks.append(Track(net="X", x1=8.5, y1=1, x2=8.5, y2=9, width=0.3, layer=F))
    design.board.vias.append(Via(net="X", x=8.5, y=5, size=0.8, drill=0.4, layers=[F, B]))
    result = route(design, FAB)
    clean(result)
    assert len(result.design.board.vias) == 3


def test_keepout_is_avoided_on_its_layers():
    design = pair()
    area = [(8, 0), (9, 0), (9, 10), (8, 10)]
    design.board.zones.append(Zone(layers=[F], polygon=area, keepout=True))
    result = route(design, FAB)
    clean(result)
    for t in result.design.board.tracks:
        if t.layer == F:
            assert max(t.x1, t.x2) + t.width / 2 <= 8 or min(t.x1, t.x2) - t.width / 2 >= 9


def test_unplated_hole_keeps_tracks_away():
    design = pair()
    design.board.pads.append(
        Pad(ref="H1", number="", x=8.5, y=5, width=2, height=2, drill=2, plated=False)
    )
    result = route(design, FAB)
    clean(result)
    assert not result.design.board.vias


def test_saved_fill_connects_until_the_board_changes():
    design = pair()
    area = [(3, 3), (14, 3), (14, 7), (3, 7)]
    design.board.zones.append(Zone(net="A", layers=[F], polygon=area, filled={F: [area]}))
    for p in design.board.pads:
        p.net = "A"
    assert unrouted(design) == []
    design.board.pads.append(Pad(ref="R3", number="1", net="A", x=17, y=5, width=1, height=1,
                                 layers=[F]))  # fmt: skip
    result = route(design, FAB)
    clean(result)
    assert result.design.board.tracks
    # A track of the same net cannot cut the pour, one of another net can.
    assert result.design.board.zones[0].filled == {F: [area]}
    design.board.zones[0].net = "B"
    assert route(design, FAB).design.board.zones[0].filled == {}
    assert len(design.board.zones[0].filled) == 1


def test_tracks_run_straight_or_at_45_degrees():
    placed = {"R1": (R, 5.037, 5.021), "R2": (R, 15.411, 11.683, 90)}
    design = make(placed, {"A": ["R1.2", "R2.1"], "B": ["R1.1", "R2.2"]}, (20, 16))
    result = route(design, FAB)
    clean(result)
    for t in result.design.board.tracks:
        dx, dy = abs(t.x1 - t.x2), abs(t.y1 - t.y2)
        assert min(dx, dy, abs(dx - dy)) < 1e-4, t


def test_tracks_end_on_pad_centres():
    result = route(pair(x=12.037, y=5.021), FAB)
    ends = [p for t in result.design.board.tracks for p in ((t.x1, t.y1), (t.x2, t.y2))]
    assert (5.95, 5.0) in ends and (11.087, 5.021) in ends


def test_supply_is_widened_and_signals_are_not():
    placed = {"R1": (R, 5, 5), "R2": (R, 12, 5)}
    result = route(make(placed, {"GND": ["R1.2", "R2.1"], "SIG": ["R1.1", "R2.2"]}, (18, 10)), FAB)
    clean(result)
    widths = {t.net: t.width for t in result.design.board.tracks}
    assert widths["GND"] == 1.0 and widths["SIG"] == 0.2


def test_nothing_to_route_is_complete():
    design = make({"R1": (R, 5, 5)}, {}, (10, 10))
    result = route(design, FAB)
    assert result.complete and not result.design.board.tracks


def test_no_board():
    result = route(Design(name="x", format="kicad", source="x"), FAB)
    assert not result.complete and result.findings


def test_no_outline_still_routes():
    design = pair()
    design.board.outline = []
    assert route(design, FAB).complete


def test_net_names_come_from_the_netlist_when_pads_have_none():
    design = pair()
    for p in design.board.pads:
        p.net = None
    result = route(design, FAB)
    assert result.complete and result.design.board.tracks


def test_verify_sees_damage_the_router_did_not_make():
    good = route(generated(5), FAB).design
    assert verify(good, FAB)[0]
    cut = good.model_copy(deep=True)
    removed = max(cut.board.tracks, key=lambda t: math.dist((t.x1, t.y1), (t.x2, t.y2)))
    cut.board.tracks.remove(removed)
    complete, missing, _ = verify(cut, FAB)
    assert not complete and removed.net in {n for n, _, _ in missing}
    short = good.model_copy(deep=True)
    short.board.tracks[0].net = "other"
    assert not verify(short, FAB)[0]


def status_light() -> Design:
    """Regulator, 8-pin chip, LED and two headers, on a layout that one layer can just join."""
    body = [(x, y) for x, ys in ((19.925, (0, 1, 2, 3)), (24.875, (3, 2, 1, 0)))
            for y in (6.695 + 1.27 * k for k in ys)]  # fmt: skip
    tab = [("1", 15.25, 10.1, 2.0, 1.5, None), ("2", 15.25, 7.8, 2.0, 1.5, None),
           ("2", 8.95, 7.8, 2.0, 3.8, None), ("3", 15.25, 5.5, 2.0, 1.5, None)]  # fmt: skip
    pins = {
        "U1": smd(body, 1.95, 0.6),
        "U2": tab,
        "C1": smd([(15.25, 2.8), (13.35, 2.8)], 1.0, 1.45),
        "C2": smd([(17.9, 5.05), (17.9, 3.15)], 1.45, 1.0),
        "C3": smd([(17.6, 7.225), (17.6, 8.775)], 0.95, 0.9),
        "R1": smd([(19.2, 16.275), (19.2, 17.925)], 0.95, 0.8),
        "D1": smd([(22.8375, 16.5), (20.9625, 16.5)], 0.975, 1.4),
        "J1": [(str(i + 1), 5.575 - 2.54 * i, 6.2, 1.7, 1.7, 1.0) for i in range(2)],
        "J2": [(str(i + 1), 24.31 - 2.54 * i, 13.5, 1.7, 1.7, 1.0) for i in range(4)],
    }
    nets = {
        "5V": ["J1.1", "U2.3", "C1.1"],
        "3V3": ["U2.2", "C2.1", "C3.1", "U1.1", "J2.1"],
        "GND": ["J1.2", "U2.1", "C1.2", "C2.2", "C3.2", "U1.8", "D1.1", "J2.4"],
        "UPDI": ["U1.6", "J2.2"], "SPARE": ["U1.4", "J2.3"],
        "LED": ["U1.7", "R1.1"], "LED_A": ["R1.2", "D1.2"],
    }  # fmt: skip
    return make({ref: (pads, 0, 0) for ref, pads in pins.items()}, nets, (27.6, 21.3))


@pytest.mark.parametrize("seed", range(3))
def test_a_tight_board_on_one_layer(seed):
    result = route(status_light(), MILL, seed=seed)
    clean(result, MILL)
    assert not result.design.board.vias and {t.layer for t in result.design.board.tracks} == {F}
