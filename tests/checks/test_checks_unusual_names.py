import os
from pathlib import Path

import pytest
from checks_helpers import Builder
from renaming import assert_names_do_not_matter, renamed

from freppy.checks import names, run_checks
from freppy.checks.kinds import kind_of
from freppy.ingest import load
from freppy.models import Part, Pin


def board(ground="GND", supply="+3V3", chip="U1", **kw):
    b = Builder().part(chip, "X", {"1 VDD": supply, "2 GND": ground, "3 IO": "S"}, **kw)
    return b.two("R1", "10k", "S", ground).two("C1", "100nF", supply, ground)


def gaps(b):
    return {f.rule: f for f in run_checks(b.design(), {}) if f.is_gap}


@pytest.mark.parametrize(
    "net",
    [
        "<GND>",
        "[GND]",
        "/power/<GND>",
        "</power/GND>",
        "GND_1",
        "PWR.GND",
        "/IO.AGND",
        "D_GND",
        "0",
    ],
)
def test_unusual_grounds(net):
    assert names.is_ground(net)


@pytest.mark.parametrize(
    ("net", "volts"),
    [
        ("<+3V3>", 3.3), ("/power/[+5V]", 5), ("+5V_2", 5), ("PWR.+3V3", 3.3), ("VCC_3.3V", 3.3),
        ("VCC_1", None), ("<VBAT>", None),
    ],
)  # fmt: skip
def test_unusual_supplies(net, volts):
    assert names.supply(net) == (True, volts)


@pytest.mark.parametrize("net", ["VIN_1", "UART2.TX", "<Net-(U1-VDD)>", "V1.2", "/0", "D_1", "1"])
def test_still_not_rails(net):
    assert names.supply(net)[0] is False
    assert not names.is_ground(net)


@pytest.mark.parametrize(
    ("ref", "kind"),
    [
        ("U_MCU_1", "U"), ("U1A", "U"), ("MCU-U1", "U"), ("U100_1", "U"), ("C_EMMC_1", "C"),
        ("MCU-C4", "C"), ("LED_PWR_1", "D"), ("MCU1", "U"), ("JTAG1", "J"), ("RV1", "?"),
        ("V_MCU_1", "?"), ("X", "X"), ("", "?"), ("***", "?"),
    ],
)  # fmt: skip
def test_kind_from_the_reference(ref, kind):
    pins = [Pin(number=str(n)) for n in range(1, 4)]
    assert kind_of(Part(ref=ref, pins=pins)) == kind


@pytest.mark.parametrize(
    ("kind", "part"),
    [
        ("C", {"value": "100nF"}), ("R", {"value": "4k7"}), ("L", {"value": "10uH"}),
        ("C", {"footprint": "Capacitor_SMD:C_0402_1005Metric"}),
        ("J", {"footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm"}),
        ("U", {"lib_id": "74xx:74HC00"}), ("?", {"value": "16M"}), ("?", {"value": "100n"}),
    ],
)  # fmt: skip
def test_kind_without_a_useful_reference(kind, part):
    assert kind_of(Part(ref="N7", pins=[Pin(number="1"), Pin(number="2")], **part)) == kind


def test_pins_outrank_the_reference():
    def kind(ref, *pins, **kw):
        found = [Pin(number=str(n), name=name) for n, name in enumerate(pins, 1)]
        return kind_of(Part(ref=ref, pins=found, **kw))

    assert kind("P_CH_FET_1", "G", "S", "D") == "Q"
    assert kind("D3", "VDD", "DOUT", "VSS", "DIN") == "U"
    assert kind("D3", "GND", "IO1", "IO2", "VCC", lib_id="Power_Protection:PRTR5V0U2X") == "D"
    assert kind("J_PWR_1", "VCC", "GND", "TX") == "J"


def test_a_design_that_is_understood_has_no_gap():
    assert gaps(board()) == {}


@pytest.mark.parametrize(
    ("how", "rule", "named"),
    [
        ({"ground": "MASSE"}, "ground-not-recognised", "MASSE"),
        ({"supply": "HOT"}, "supply-not-recognised", "HOT"),
    ],
)
def test_no_known_rail_is_said(how, rule, named):
    found = gaps(board(**how))
    assert set(found) == {rule}
    assert named in found[rule].detail
    assert found[rule].severity == "info"
    assert found[rule].evidence


def test_unknown_parts_are_named_once():
    b = board()
    for ref in ("ZZ1", "ZZ2"):
        b.part(ref, "THING", {"1 A1": "S", "2 A2": "GND", "3 A3": "+3V3"})
    found = gaps(b)
    assert set(found) == {"parts-not-recognised"}
    assert "ZZ1, ZZ2" in found["parts-not-recognised"].title


def test_known_parts_without_rules_are_no_gap():
    b = board().part("K1", "RELAY", {"1 1": "S", "2 2": "GND", "3 3": "+3V3"})
    b.two("X_1", "", "S", "GND", lib_id="Device:Thermistor_NTC").part("LOGO1", "", {})
    assert gaps(b) == {}


def test_no_chip_needs_no_rail():
    assert gaps(Builder().two("R1", "1k", "A", "B").two("C1", "1n", "A", "B")) == {}


def test_a_net_in_brackets_is_another_net():
    b = Builder().part("U1", "X", {"1 A": "<SPI_SCK>", "2 B": "SPI_SCK"})
    b.part("U2", "Y", {"1 A": "SPI_SCK"})
    (found,) = [f for f in run_checks(b.design(), {}) if f.rule == "net-name-typo"]
    assert found.locations[0].net == "<SPI_SCK>"


def test_findings_survive_references_without_meaning():
    b = Builder().part("U1", "X", {"1 VDD": "+3V3", "2 GND": "GND", "3 IO": "S"})
    b.part("D1", "", {"1 K": "+5V", "2 A": "GND"}, lib_id="my:RED_LED").two("R1", "1k", "+5V", "S")
    before = run_checks(b.design(), {})
    design, _ = renamed(b.design(), {}, ref=lambda ref: f"N{sum(map(ord, ref))}")
    assert sorted(f.rule for f in before) == sorted(f.rule for f in run_checks(design, {}))
    assert before


FOLDER = os.environ.get("FREPPY_DESIGNS")


@pytest.mark.skipif(not FOLDER, reason="FREPPY_DESIGNS names no folder of local designs")
def test_local_designs():
    for path in sorted(Path(FOLDER or ".").rglob("*.kicad_pro")):
        assert_names_do_not_matter(load(path))
