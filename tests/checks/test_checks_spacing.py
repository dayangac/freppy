from __future__ import annotations

import pytest

from freppy.checks import run_checks
from freppy.checks.spacing import INNER, LEAD, OUTSIDE, class_gaps, net_gaps, search_gaps, wanted
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Track, Zone

MINE = {"voltage-spacing", "mains-not-checked", "voltage-not-known"}


def board(nets, tracks=(), zones=(), layers=("F.Cu", "B.Cu"), volts=None, drill=None):
    """One 1 mm pad per (ref, pin, net, x, y)."""
    pads = [
        Pad(ref=r, number=p, net=n, x=x, y=y, width=1, height=1, drill=drill,
            layers=["*.Cu"] if drill else ["F.Cu"])
        for r, p, n, x, y in nets
    ]  # fmt: skip
    refs = dict.fromkeys(p.ref for p in pads)
    names = dict.fromkeys([p.net for p in pads] + [t.net for t in tracks] + [z.net for z in zones])
    return Design(
        name="t", format="kicad", source="t",
        parts=[Part(ref=r, value="", pins=[Pin(number=p.number, net=p.net) for p in pads if p.ref == r])
               for r in refs],
        nets=[Net(name=n, volts=(volts or {}).get(n),
                  nodes=[Node(ref=p.ref, pin=p.number) for p in pads if p.net == n]) for n in names],
        board=Board(outline=[[(-20, -20), (40, -20), (40, 40), (-20, 40)]], layers=list(layers),
                    pads=pads, tracks=list(tracks), zones=list(zones)),
    )  # fmt: skip


def found(design):
    return {f.rule: f for f in run_checks(design, {}) if f.rule in MINE}


def beside(net, gap=0.2, other="GND", layer="F.Cu", **more):
    """A track of `other` this far from a track of `net`."""
    lines = [
        Track(net=net, x1=0, y1=0, x2=10, y2=0, width=0.2, layer=layer),
        Track(net=other, x1=0, y1=0.2 + gap, x2=10, y2=0.2 + gap, width=0.2, layer=layer),
    ]
    return board([], lines, **more)


def test_ground_beside_180_volts_is_too_close():
    f = found(beside("+180V"))["voltage-spacing"]
    assert "0.20 mm apart, 1.25 mm wanted for 180 V" in f.title
    assert {x.net for x in f.locations} == {"+180V", "GND"}
    assert f.locations[0].y == pytest.approx(0.2) and 0 <= f.locations[0].x <= 10
    assert "safe" not in f.title and f.severity == "warning"


@pytest.mark.parametrize("net", ["+5V", "+3V3", "+24V", "+30V", "VIN", "VBUS", "SDA", "Net-(U1-X)"])
def test_a_low_voltage_or_no_known_one_gets_nothing(net):
    assert found(beside(net, 0.1)) == {}


@pytest.mark.parametrize("net", ["HV_400V", "VBAT_48V", "400V", "+400V", "400VDC", "HV_1KV", "/power/HV_400V"])
def test_a_name_that_states_a_voltage_counts(net):
    assert "voltage-spacing" in found(beside(net, 0.3))


@pytest.mark.parametrize("net", ["HV_400V_SENSE", "400V_OK", "MAINS_DETECT", "LIVE", "NEUTRAL", "LINE",
                                 "AC1", "LINE_OUT", "L", "N", "HV", "PHASE"])  # fmt: skip
def test_a_name_that_may_mean_something_else_does_not(net):
    assert found(beside(net)) == {}


def test_48_volts():
    assert "0.64 mm wanted for 48 V" in found(beside("+48V", 0.5))["voltage-spacing"].title
    assert found(beside("+48V", 0.64)) == {}


def test_the_plan_outranks_the_name():
    assert "for 60 V" in found(beside("VMOT", volts={"VMOT": 60}))["voltage-spacing"].title
    assert found(beside("+48V", volts={"+48V": 12})) == {}


def test_a_negative_and_a_positive_supply_add_up():
    assert "for 48 V" in found(beside("+24V", other="-24V"))["voltage-spacing"].title


def test_two_nets_of_the_same_high_voltage_need_no_room():
    assert found(beside("+180V", other="180V", volts={"180V": 180})) == {}


def test_the_unknown_is_said_once():
    lines = [Track(net="+180V", x1=0, y1=0, x2=10, y2=0, width=0.2, layer="F.Cu")]
    lines += [Track(net=n, x1=0, y1=y, x2=10, y2=y, width=0.2, layer="F.Cu")
              for n, y in (("SENSE", 0.5), ("GATE", -0.5))]  # fmt: skip
    f = found(board([], lines))
    assert set(f) == {"voltage-not-known"}
    assert f["voltage-not-known"].title == "Not checked, the voltage of GATE, SENSE is not known"
    assert f["voltage-not-known"].is_gap


def test_inner_layers_need_less_than_outer_ones():
    stack = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert found(beside("+180V", 0.21, layer="In1.Cu", layers=stack)) == {}
    f = found(beside("+180V", 0.15, layer="In1.Cu", layers=stack))["voltage-spacing"]
    assert "0.2 mm wanted" in f.title and "inner layers (B1)" in f.detail and "In1.Cu" in f.detail
    assert found(beside("+180V", 0.21, layers=stack))


def test_copper_on_different_layers_is_not_compared():
    lines = [Track(net=n, x1=0, y1=0, x2=9, y2=0, width=1, layer=k)
             for n, k in (("+180V", "F.Cu"), ("GND", "B.Cu"))]  # fmt: skip
    assert found(board([], lines)) == {}


def test_a_filled_area_beside_a_high_voltage_pad():
    ring = [(0.8, -5), (9, -5), (9, 5), (0.8, 5)]
    area = Zone(net="GND", layers=["F.Cu"], polygon=ring, filled={"F.Cu": [ring]})
    f = found(board([("J1", "1", "+180V", 0, 0)], zones=[area]))["voltage-spacing"]
    assert "0.30 mm apart, 1.25" in f.title
    assert f.locations[0].x == pytest.approx(0.65) and -0.6 <= f.locations[0].y <= 0.6


def test_an_area_that_is_not_filled_is_not_judged():
    area = Zone(net="GND", layers=["*.Cu"], polygon=[(-5, -5), (9, -5), (9, 5), (-5, 5)])
    f = found(board([("J1", "1", "+180V", 0, 0)], zones=[area]))
    assert set(f) == {"voltage-not-known"} and "area on GND is not filled" in f["voltage-not-known"].title


def test_pins_of_one_part_use_the_column_for_leads():
    close = board([("Q1", "1", "+180V", 0, 0), ("Q1", "2", "GND", 1.7, 0)])
    f = found(close)["voltage-spacing"]
    assert "0.70 mm apart, 0.8 mm" in f.title and "footprint of Q1 sets" in f.detail
    assert found(board([("Q1", "1", "+180V", 0, 0), ("Q1", "2", "GND", 1.9, 0)])) == {}
    assert found(board([("Q1", "1", "+180V", 0, 0), ("Q2", "2", "GND", 1.9, 0)]))


def test_a_track_inside_its_pad_is_no_nearer_than_the_pad():
    pins = [("Q1", "1", "+180V", 0, 0), ("Q1", "2", "GND", 1.9, 0)]
    inside = Track(net="+180V", x1=0, y1=0, x2=0.45, y2=0, width=0.1, layer="F.Cu")
    assert found(board(pins, [inside])) == {}
    beyond = Track(net="+180V", x1=0, y1=0, x2=0.6, y2=0, width=0.1, layer="F.Cu")
    assert "0.75 mm apart, 1.25" in found(board(pins, [beyond]))["voltage-spacing"].title


RELAY = [("K1", "1", "+5V", 0, 0), ("K1", "2", "COIL", 0, 5), ("K1", "3", "MAINS_L", 15, 0),
         ("K1", "4", "LOAD", 15, 5)]  # fmt: skip


def test_a_relay_on_mains_cannot_be_checked_though_its_gaps_are_wide():
    f = found(board(RELAY))
    assert set(f) == {"mains-not-checked"}
    assert f["mains-not-checked"].title.startswith("freppy cannot check this")
    assert [x.net for x in f["mains-not-checked"].locations] == ["MAINS_L"]


@pytest.mark.parametrize(
    "nets", [{"230VAC"}, {"230V"}, {"MAINS_230V"}, {"AC_L", "AC_N"}, {"LIVE", "NEUTRAL"}, {"L", "N", "PE"}]
)
def test_names_of_mains(nets):
    pads = [("J1", str(i), n, 15 * i, 0) for i, n in enumerate(sorted(nets))]
    assert set(found(board(pads))) == {"mains-not-checked"}


@pytest.mark.parametrize("nets", [{"+230V"}, {"230VDC"}, {"24VAC"}, {"L", "N"}, {"LINE", "N"}])
def test_what_is_not_mains(nets):
    pads = [("J1", str(i), n, 15 * i, 0) for i, n in enumerate(sorted(nets))]
    assert found(board(pads)) == {}


def test_mains_counts_with_its_peak():
    assert "2.5 mm wanted for 325 V" in found(beside("230VAC"))["voltage-spacing"].title
    planned = beside("AC_L", other="AC_N", volts={"AC_L": 230, "AC_N": 230})
    assert "for 325 V" in found(planned)["voltage-spacing"].title


def test_mains_is_said_without_a_board_too():
    design = board(RELAY).model_copy(update={"board": None})
    assert set(found(design)) == {"mains-not-checked"}


def test_copper_that_touches_is_left_to_other_checks():
    assert found(beside("+180V", -0.1)) == {}


@pytest.mark.parametrize(
    ("volts", "column", "gap"),
    [(15, OUTSIDE, 0.1), (15.1, LEAD, 0.25), (48, OUTSIDE, 0.64), (100, INNER, 0.1), (100.5, INNER, 0.2),
     (150, OUTSIDE, 0.64), (180, OUTSIDE, 1.25), (300, OUTSIDE, 1.25), (301, OUTSIDE, 2.5),
     (600, OUTSIDE, 3.0), (600, INNER, 0.5), (-180, LEAD, 0.8)],
)  # fmt: skip
def test_the_table(volts, column, gap):
    assert wanted(volts, column) == pytest.approx(gap)


def test_the_room_that_a_search_must_keep():
    assert net_gaps(beside("+180V")) == {"+180V": 1.25}
    assert net_gaps(beside("+5V")) == {} and net_gaps(beside("+24V")) == {}
    design = board([("Q1", "1", "+180V", 0, 0), ("Q1", "2", "GND", 1.7, 0), ("J1", "1", "+180V", 9, 9)])
    assert class_gaps(design) == {"+180V": 0.7}
    assert search_gaps(design) == {("", "+180V"): 1.25, ("Q1", "1"): 1.05}
