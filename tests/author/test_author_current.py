from __future__ import annotations

import pytest

from freppy.author.ampacity import heavy_pins, net_amps, thin_copper, unknown_currents, widths_for
from freppy.author.plan import Plan, PlanPart
from freppy.author.toolkit import Toolkit
from freppy.machine import get_machine
from freppy.models import Board, Design, Pad, Part, PartShape, Pin, Severity, Track, Via, Zone
from freppy.route import route

FAB = get_machine("jlcpcb-2layer")
SIZE = [(0, 0), (30, 0), (30, 10), (0, 10)]


def pad(ref, x, y=5.0, size=(2, 2), net="VM", number="1", **more):
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=size[0], height=size[1],
               layers=["F.Cu"], **more)  # fmt: skip


def track(x1, x2, width, y=5.0, layer="F.Cu", net="VM"):
    return Track(net=net, x1=x1, y1=y, x2=x2, y2=y, width=width, layer=layer)


def plan_of(amps=2.0, refs=("J1", "U1"), **values):
    shape = PartShape(name="s", source="s", pads=[Pad(ref="", number="1", x=0, y=0, width=1, height=1,
                                                      layers=["F.Cu"])])  # fmt: skip
    parts = [PlanPart(ref=r, value=values.get(r, ""), role="", source="s", shape=shape) for r in refs]
    return Plan(title="t", parts=parts, nets={"VM": [(r, "1") for r in refs]},
                currents={"VM": amps} if amps else {}, volts={"VM": 12})  # fmt: skip


def judged(pads, tracks=(), vias=(), zones=(), amps=2.0, plan=None):
    plan = plan or plan_of(amps, sorted({p.ref for p in pads if p.net == "VM"}))
    parts = [Part(ref=p.ref, value="", pins=[Pin(number="1", net=p.net)]) for p in pads]
    board = Board(outline=[SIZE], pads=pads, tracks=list(tracks), vias=list(vias), zones=list(zones))
    design = Design(name="t", format="kicad", source="t", parts=parts, nets=[], board=board)
    return thin_copper(plan, design, FAB, Toolkit())


ENDS = [pad("J1", 3), pad("U1", 27)]


def test_the_width_follows_from_the_current():
    assert widths_for(plan_of(3), FAB) == {"VM": pytest.approx(0.91, abs=0.02)}
    assert widths_for(plan_of(0.01), FAB) == {"VM": pytest.approx(FAB.min_track, abs=0.01)}
    assert widths_for(plan_of(None), FAB) == {}


def test_ground_returns_the_largest_current():
    plan = plan_of(2)
    plan.nets["GND"] = [("J1", "2"), ("U1", "2")]
    plan.currents["+5V"] = 9
    assert net_amps(plan) == {"VM": 2, "GND": 2}


def test_a_wide_track_passes_and_a_thin_one_is_named():
    assert judged(ENDS, [track(3, 27, 0.6)]) == []
    [found] = judged(ENDS, [track(3, 27, 0.2)])
    assert found.severity == Severity.error and found.rule == "author.thin-copper"
    assert "VM carries 2 A but is only 0.20 mm wide" in found.title
    assert "0.52 mm" in found.detail


def test_one_thin_piece_in_the_middle_is_enough_to_fail():
    pieces = [track(3, 13, 0.6), track(13, 16, 0.3), track(16, 27, 0.6)]
    assert "0.30 mm" in judged(ENDS, pieces)[0].title


def test_only_the_last_two_millimetres_to_a_small_pad_may_be_narrow():
    small = [pad("J1", 3), pad("U1", 27, size=(1, 0.3))]
    assert judged(small, [track(3, 25, 0.6), track(25, 27, 0.3)]) == []
    assert judged(small, [track(3, 23, 0.6), track(23, 27, 0.3)])
    assert judged(small, [track(3, 25, 0.6), track(25, 27, 0.2)]), "thinner than the pad allows"
    assert judged(ENDS, [track(3, 25, 0.6), track(25, 27, 0.3)]), "this pad has room"


def test_a_branch_to_a_light_part_may_be_thin():
    pads = [*ENDS, pad("C1", 15, 8), pad("R1", 20, 8), pad("D1", 10, 8)]
    twigs = [Track(net="VM", x1=x, y1=5, x2=x, y2=8, width=0.2, layer="F.Cu") for x in (15, 20)]
    plan = plan_of(2, ["C1", "J1", "R1", "U1"], R1="4.7k")
    plan.part("C1").shape.pads.append(plan.part("C1").shape.pads[0].model_copy(update={"number": "2"}))
    assert judged(pads[:4], [track(3, 27, 0.6), *twigs], plan=plan) == []
    shunt = plan.model_copy(deep=True)
    shunt.part("R1").value = "0.1"
    assert judged(pads[:4], [track(3, 27, 0.6), *twigs], plan=shunt)
    assert ("R1", "1") in heavy_pins(shunt, "VM")


def vias_at(x, drills):
    return [Via(net="VM", x=x, y=5 + 0.8 * n, size=d + 0.4, drill=d, layers=["F.Cu", "B.Cu"])
            for n, d in enumerate(drills)]  # fmt: skip


@pytest.mark.parametrize(("drills", "good"), [([0.3], False), ([0.4], True), ([0.3, 0.3], True)])
def test_a_via_needs_the_same_copper_as_the_track(drills, good):
    pads = [ENDS[0], ENDS[1].model_copy(update={"layers": ["B.Cu"]})]
    tracks = [track(3, 15, 0.6), track(15, 27, 0.6, layer="B.Cu")]
    for t in list(tracks) if len(drills) > 1 else []:
        tracks.append(Track(net="VM", x1=15, y1=5, x2=15, y2=5.8, width=0.6, layer=t.layer))
    assert (judged(pads, tracks, vias_at(15, drills)) == []) is good


def area(filled=None, solid=True):
    return Zone(net="VM", layers=["F.Cu"], polygon=[(1, 1), (29, 1), (29, 9), (1, 9)], solid=solid,
                filled=filled or {})  # fmt: skip


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize(("neck", "good"), [(2.0, True), (0.3, False)])
def test_an_area_counts_only_if_its_narrowest_neck_is_wide_enough(neck, good, saved):
    low, high = 5 - neck / 2, 5 + neck / 2
    if saved:
        loop = [(1, 1), (14, 1), (14, low), (16, low), (16, 1), (29, 1), (29, 9), (16, 9), (16, high),
                (14, high), (14, 9), (1, 9)]  # fmt: skip
        assert (judged(ENDS, zones=[area({"F.Cu": [loop]})]) == []) is good
        return
    half = (5 - neck / 2 - 0.2) / 2
    wall = [pad(f"X{k}", 15, y, size=(1, 2 * half), net="A") for k, y in ((1, half), (2, 10 - half))]
    assert (judged([*ENDS, *wall], zones=[area()]) == []) is good


def test_thermal_spokes_count_by_their_width():
    assert judged(ENDS, zones=[area(solid=False)], amps=2) == []
    assert judged(ENDS, zones=[area(solid=False)], amps=9)


def test_a_net_without_a_known_current_is_noted_not_judged():
    plan = plan_of(None)
    assert judged(ENDS, [track(3, 27, 0.2)], plan=plan) == []
    plan.nets["+5V"] = [("J1", "3")]
    assert "+5V" in unknown_currents(plan)[0].title


def test_the_router_keeps_the_width_and_narrows_only_at_a_small_pad():
    fine = [pad("U1", 25, 5 + 0.65 * k, size=(1.5, 0.4), net=n, number=str(k + 2))
            for k, n in ((-1, "A"), (0, "VM"), (1, "B"))]  # fmt: skip
    pads = [pad("J1", 3), *fine, pad("X1", 10, 8, net="A"), pad("X2", 14, 2, net="B")]
    parts = [Part(ref=r, value="", pins=[Pin(number=p.number, net=p.net) for p in pads if p.ref == r])
             for r in ("J1", "U1", "X1", "X2")]  # fmt: skip
    board = Board(outline=[SIZE], pads=pads)
    design = Design(name="t", format="kicad", source="t", parts=parts, nets=[], board=board)
    done = route(design, FAB, widths={"VM": 0.9})
    assert done.complete and not [f for f in done.findings if f.rule == "route.narrow"]
    plan = plan_of(2.9)
    plan.nets["VM"] = [("J1", "1"), ("U1", "2")]
    assert thin_copper(plan, done.design, FAB, Toolkit()) == []
    plain = route(design, FAB)
    assert plain.complete and thin_copper(plan, plain.design, FAB, Toolkit())
