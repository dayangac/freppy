from __future__ import annotations

import pytest

from freppy.checks import run_checks
from freppy.checks.circuit import Circuit
from freppy.checks.contacts import contact_nets, contact_pins
from freppy.checks.spacing import INNER, LEAD, OUTSIDE, allowed
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Track, Zone


def part(ref, pins, lib_id=None, value="", footprint=None):
    """Pins are written "number" or "number name"."""
    made = [Pin(number=k.split(" ")[0], name=(k.split(" ") + [""])[1], net=n) for k, n in pins.items()]
    return Part(ref=ref, value=value, lib_id=lib_id, footprint=footprint, pins=made)


def design(*parts, volts=None, board=None):
    nets = {}
    for p in parts:
        for pin in p.pins:
            nets.setdefault(pin.net, []).append(Node(ref=p.ref, pin=pin.number))
    return Design(name="t", format="kicad", source="t", parts=list(parts), board=board,
                  nets=[Net(name=n, nodes=k, volts=(volts or {}).get(n)) for n, k in nets.items()])  # fmt: skip


def nets_of(*parts):
    return contact_nets(Circuit(design(*parts), {}))


IEC = {"11": "COM", "12": "NC1", "14": "NO", "A1": "+5V", "A2": "COIL"}
PLAIN = {"1": "COM", "2": "COIL", "3": "NC1", "4": "NO", "5": "+5V"}
DIODE = part("D1", {"1 K": "+5V", "2 A": "COIL"}, "Device:D")
DRIVER = part("Q1", {"1 B": "IN", "2 E": "GND", "3 C": "COIL"}, "Transistor_BJT:BC817")


def test_a_relay_whose_pins_say_what_they_are():
    assert nets_of(part("K1", IEC, "Relay:Relay_SPDT")) == {"K1": {"COM", "NC1", "NO"}}
    assert nets_of(part("K1", IEC, footprint="Relay_THT:Relay_SPDT_Schrack-RT1-FormC_RM5mm"))


@pytest.mark.parametrize("helper", [DIODE, DRIVER])
def test_a_relay_with_plain_numbers_is_read_from_its_wiring(helper):
    relay = part("K1", PLAIN, footprint="Relay_THT:Relay_SPDT_Omron-G5LE-1")
    assert nets_of(relay, helper) == {"K1": {"COM", "NC1", "NO"}}
    assert nets_of(relay) == {}


@pytest.mark.parametrize(
    ("made", "nets"),
    [
        (part("Q2", {"1 A1": "A", "2 A2": "B", "3 G": "C"}, "Triac_Thyristor:TIC226"), {"A", "B"}),
        (part("Q2", {"1 MT1": "A", "2 MT2": "B", "3 G": "C"}, value="BT136"), {"A", "B"}),
        (part("U2", {"1": "LED", "2": "GND", "4": "A", "6": "B"}, "Relay_SolidState:MOC3021M"), {"A", "B"}),
        (part("U2", {"1": "LED", "2": "GND", "4": "A", "6": "B"}, value="MOC3041"), {"A", "B"}),
        (part("U2", {"1": "LED", "2": "GND", "3": "A", "4": "B"}, "Relay_SolidState:CPC1017N"), {"A", "B"}),
        (part("SW1", {"1 A": "A", "2 B": "B"}, "Switch:SW_SPST", "Rocker 250VAC 10A"), {"A", "B"}),
    ],
)
def test_other_parts_that_switch_a_load(made, nets):
    assert nets_of(made) == {made.ref: nets}


@pytest.mark.parametrize(
    "made",
    [
        part("SW1", {"1 A": "BTN", "2 B": "GND"}, "Switch:SW_Push"),
        part("SW1", {"1 A": "BTN", "2 B": "GND"}, "Switch:SW_SPST", "12V 50mA"),
        part("J2", {"1 Pin_1": "A", "2 Pin_2": "B"}, "Connector:Conn_01x02", "Relay out"),
        part("U3", {"1 I1": "IN", "18 O1": "COIL"}, "Driver_Relay:ULN2003A"),
        part("Q1", {"1 G": "IN", "2 D": "A", "3 S": "GND"}, "Transistor_FET:IRLZ44N"),
        part("K1", {"13": "+12V", "14": "GND", "A1": "+5V", "A2": "COIL"}, "Relay:Relay_SPST-NO"),
    ],
)
def test_what_switches_no_load_of_its_own(made):
    assert nets_of(made) == {}


def test_not_connected_pins_are_left_out():
    relay = part("K1", IEC | {"12": "unconnected-(K1-Pad12)"}, "Relay:Relay_SPDT")
    assert [p.number for p in contact_pins(Circuit(design(relay), {}))["K1"]] == ["11", "14"]


def beside(gap, volts=None, zones=(), layer="F.Cu", made=None):
    made = made or part("K1", IEC, "Relay:Relay_SPDT")
    pads = [Pad(ref=made.ref, number=p.number, net=p.net, x=20 * i, y=0, width=2, height=2, drill=1, layers=["*.Cu"])
            for i, p in enumerate(made.pins)]  # fmt: skip
    tracks = [Track(net="GND", x1=-1, y1=1.1 + gap, x2=1, y2=1.1 + gap, width=0.2, layer=layer)]
    board = Board(outline=[[(-9, -9), (99, -9), (99, 9), (-9, 9)]], layers=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                  pads=pads, tracks=tracks, zones=list(zones))  # fmt: skip
    return design(made, DRIVER, volts=volts, board=board)


def found(d):
    return [f for f in run_checks(d, {}) if f.rule == "contact-spacing"]


@pytest.mark.parametrize(
    ("gap", "says", "severity"),
    [(0.2, "0.20 mm from GND: only for up to 30 V", "warning"), (0.64, "only for up to 150 V", "info"),
     (1.3, "only for up to 300 V", "info"), (2.6, "only for up to 520 V", "info"),
     (0.05, "too near for any voltage", "warning")],
)  # fmt: skip
def test_the_gap_says_what_the_contacts_are_good_for(gap, says, severity):
    f = found(beside(gap))[0]
    assert f.title.startswith("The contacts of K1 are") and says in f.title and f.severity == severity
    assert "Mains on these contacts needs an expert" in f.detail
    assert {x.net for x in f.locations} == {"COM", "GND"} and f.locations[0].ref == "K1"


def test_inner_layers_have_their_own_column():
    assert "up to 300 V" in found(beside(0.2, layer="In1.Cu"))[0].title


def test_known_volts_need_no_such_finding():
    assert found(beside(0.2, volts={"COM": 12})) == []


@pytest.mark.parametrize(("common", "findings"), [("+12V", 0), ("+5V", 0), ("GND", 1), ("LOAD", 1)])
def test_contacts_that_switch_a_supply_of_the_board_get_nothing(common, findings):
    relay = part("K1", {**IEC, "11": common, "12": "unconnected-(K1-Pad12)"}, "Relay:Relay_SPDT")
    lines = [Track(net="NO", x1=0, y1=0, x2=10, y2=0, width=0.2, layer="F.Cu"),
             Track(net="SIG", x1=0, y1=0.4, x2=10, y2=0.4, width=0.2, layer="F.Cu")]  # fmt: skip
    board = Board(outline=[[(-9, -9), (99, -9), (99, 9), (-9, 9)]], layers=["F.Cu", "B.Cu"], tracks=lines)
    assert len(found(design(relay, part("R1", {"1": "SIG", "2": "GND"}), board=board))) == findings


def test_a_button_on_a_low_voltage_net_gets_nothing():
    button = part("SW1", {"1 A": "BTN", "2 B": "GND"}, "Switch:SW_Push")
    assert found(beside(0.2, made=button)) == []


def test_an_area_without_fill_is_named():
    area = Zone(net="GND", layers=["B.Cu"], polygon=[(-9, -9), (99, -9), (99, 9), (-9, 9)])
    assert "area on GND is not filled" in found(beside(0.2, zones=[area]))[0].detail


def test_the_table_backwards():
    assert [allowed(g, OUTSIDE) for g in (0.09, 0.1, 0.63, 0.64, 1.25, 2.49, 2.5)] == [0, 30, 30, 150, 300, 300, 500]
    assert allowed(0.2, INNER) == 300 and allowed(0.4, LEAD) == 50 and allowed(3.0, OUTSIDE) == pytest.approx(600)
