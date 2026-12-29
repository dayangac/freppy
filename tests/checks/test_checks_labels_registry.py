import pytest
from checks_helpers import Builder, repair

from freppy.checks import RULES, registry, run_checks
from freppy.models import Severity


def nets(single, shared):
    b = Builder().part("U1", "X", {"1 A": single, "2 B": shared})
    return b.part("U2", "Y", {"1 A": shared})


@pytest.mark.parametrize(
    ("single", "shared"),
    [
        ("+3.3V", "+3V3"),
        ("SPI-MOSI", "SPI_MOSI"),
        ("spi_mosi", "SPI_MOSI"),
        ("MOTOR_ENBLE", "MOTOR_ENABLE"),
        ("RSEET", "RESET"),
    ],
)
def test_typo(single, shared):
    (found,) = nets(single, shared).run("net-name-typo")
    assert found.locations[0].net == single


def test_format_only_difference_has_a_fix():
    b = nets("+3.3V", "+3V3")
    (found,) = b.run("net-name-typo")
    repair(b, found)


@pytest.mark.parametrize(
    ("single", "shared"),
    [
        ("GPIO11", "GPIO10"), ("LED_R", "LED_G"), ("USB_D+", "USB_D-"), ("MISO", "MOSI"),
        ("VDDA", "VDD"), ("RESETN", "RESET"), ("CLKA", "CLKB"), ("/a/SDA_IN", "/b/SDA-IN"),
        ("Net-(U1-A)", "Net-(U1-AB)"), ("SPI1_SCK", "SPI2_SCK"), ("+3V3A", "+3V3"),
    ],
)  # fmt: skip
def test_deliberate_names(single, shared):
    assert nets(single, shared).run("net-name-typo") == []


def test_test_point_net_is_deliberate():
    b = Builder().part("TP1", "TP", {"1 1": "RSEET"}).two("R1", "1k", "RESET", "+3V3")
    b.part("U1", "X", {"1 R": "RESET"})
    assert b.run("net-name-typo") == []


def test_ids_are_stable_and_ignore_order():
    b = Builder().part("U1", "X", {"1 VCC": "GND", "2 GND": "+3V3"})
    first = run_checks(b.design(), {})
    design = b.design()
    design.parts.reverse()
    design.nets.reverse()
    assert [f.id for f in first] == [f.id for f in run_checks(design, {})]
    assert len({f.id for f in first}) == len(first)


def test_every_finding_has_evidence_and_dnp_chip_is_ignored():
    b = Builder().part("U1", "X", {"1 VCC": "GND", "2 GND": "+3V3"})
    assert all(f.evidence and f.locations for f in run_checks(b.design(), {}))
    b.parts[0].dnp = True
    assert run_checks(b.design(), {}) == []


def test_empty_and_odd_designs_do_not_crash():
    assert run_checks(Builder().design(), {}) == []
    odd = Builder().part("?", "", {}).part("U", "~", {"1 ~": ""}).two("R1", "", None, "X")
    odd.part("J1", "", {"1 CC1": None, "2 CC2": None}, lib_id="")
    assert not [f for f in run_checks(odd.design(), {}) if f.rule == "check-failed"]


def test_a_crashing_check_is_reported(monkeypatch):
    def explode(circuit):
        raise KeyError("boom")

    broken = registry.Rule("broken", "Broken", Severity.error, frozenset(), explode)
    run_checks(Builder().design(), {})
    monkeypatch.setitem(RULES, "broken", broken)
    (found,) = run_checks(Builder().design(), {})
    assert found.rule == "check-failed"
    assert found.severity == "info"


def test_tscircuit_parts_are_recognised_by_type():
    b = Builder("tscircuit").part("MCU", "", {"1 VCC": "V3_3", "2 GND": "GND", "3 IO": "S"})
    b.parts[0].lib_id = "simple_chip"
    b.part("PWR_LED", "", {"1 anode": "GND", "2 cathode": "K"}, lib_id="simple_led")
    b.two("LIMIT", "1kΩ", "K", "V3_3", lib_id="simple_resistor")
    rules = {f.rule for f in run_checks(b.design(), {})}
    assert rules == {"decoupling-missing", "polarity-reversed"}
    b.two("BYPASS", "100nF", "V3_3", "GND", lib_id="simple_capacitor")
    assert not b.run("decoupling-missing")
