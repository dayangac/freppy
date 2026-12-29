import json
from pathlib import Path

import pytest
from checks_helpers import Builder, repair

from freppy.checks import run_checks
from freppy.models import PartFacts

# Facts extracted by a model from the public STM32F042K6 and SN65HVD230 datasheets.
FIXTURE = Path(__file__).parent / "fixtures" / "stm32f042_sn65hvd230.json"
FACTS = {ref: PartFacts.model_validate(f) for ref, f in json.loads(FIXTURE.read_text()).items()}
FACTS["U3"] = FACTS["U2"]

CAN = {
    "1 D": "CAN_TX", "2 GND": "GND", "3 VCC": "+3V3", "4 R": "CAN_RX", "5 Vref": None,
    "6 CANL": "CANL", "7 CANH": "CANH", "8 Rs": "RS",
}  # fmt: skip


def board(mcu=None, can=None, rail="+3V3", second=None):
    pins = {
        "1 VDD": "+3V3", "4 NRST": "NRST", "5 VDDA": "+3V3", "6 PA0": None, "16 VSS": "GND",
        "17 VDDIO2": "+3V3", "21 PA11": "CAN_RX", "22 PA12": "CAN_TX", "26 PB3": None,
        "29 PB6": None, "31 PB8": "BOOT0", "32 VSSA": "GND",
    }  # fmt: skip
    parts = [("U1", "STM32F042K6T6", pins | (mcu or {})), ("U2", "SN65HVD230", CAN | (can or {}))]
    if second:
        parts.append(("U3", "SN65HVD230", CAN | {"6 CANL": "L2", "7 CANH": "H2"} | second))
    b = Builder()
    for ref, value, nets in parts:
        b.part(ref, value, {k: rail if n == "+3V3" else n for k, n in nets.items()})
    b.two("C1", "100nF", rail, "GND").two("C2", "100nF", "NRST", "GND")
    return b.two("R1", "10k", "RS", "GND").two("R2", "10k", "BOOT0", "GND")


def rules(b):
    return {f.rule for f in run_checks(b.design(), FACTS)}


def test_clean_board_has_no_findings():
    assert rules(board()) == set()


def test_can_swapped_is_found_and_repaired():
    b = board(can={"1 D": "CAN_RX", "4 R": "CAN_TX"})
    (found,) = run_checks(b.design(), FACTS)
    assert found.rule == "serial-reversed"
    repair(b, found, FACTS)


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"second": {"1 D": "X"}}, "output-contention"),
        ({"mcu": {"22 PA12": None}, "second": {"4 R": "Y"}}, "input-undriven"),
        ({"mcu": {"22 PA12": None, "29 PB6": "CAN_TX"}}, "pin-lacks-function"),
        ({"mcu": {"17 VDDIO2": None}}, "required-level-floating"),
        ({"can": {"8 Rs": None}}, "required-level-floating"),
        ({"rail": "+5V"}, "supply-voltage-limit"),
    ],
)
def test_injected_faults(changes, rule):
    assert rules(board(**changes)) == {rule}


def test_five_volts_breaks_the_absolute_maximum_of_the_controller_only():
    found = {f.locations[0].ref: f.severity for f in run_checks(board(rail="+5V").design(), FACTS)}
    assert found == {"U1": "error", "U2": "warning"}


def test_swapped_symbol_pins():
    b = board()
    u2 = b.parts[1]
    u2.pin("1").name, u2.pin("4").name = "R", "D"
    assert "pinout-mismatch" in rules(b)
