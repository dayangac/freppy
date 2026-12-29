from __future__ import annotations

import pytest
from checks_helpers import Builder, pin, repair, table

LIB = "Interface_CAN_LIN:"


def can(value="TCAN1042", stb: str | None = None, name="STB", bus=True, **kw) -> Builder:
    pins = {
        "1 TXD input": "CAN_TX",
        "2 GND power_in": "GND",
        "3 VCC power_in": "+5V",
        "4 RXD output": "CAN_RX",
        "5 VIO power_in": "+3V3",
        "6 CANL bidirectional": "CANL" if bus else None,
        "7 CANH bidirectional": "CANH" if bus else None,
        f"8 {name} input": stb,
    }
    return Builder().part("U1", value, pins, lib_id=LIB + value, **kw)


def standby(board: Builder, facts=None):
    return board.run("transceiver-in-standby", facts)


@pytest.mark.parametrize(
    "value", ["TCAN1042HGV", "TCAN1044AV", "TJA1042T-3", "MCP2562-E-SN", "ISOW1044"]
)
def test_open_standby_pin_disables_known_transceivers(value):
    board = can(value)
    (found,) = standby(board)
    assert [(x.ref, x.pin) for x in found.locations] == [("U1", "8")]
    assert "open" in found.detail
    assert found.fix.summary == "Tie U1 STB to GND"
    repair(board, found)


@pytest.mark.parametrize("value", ["TCAN334", "TJA1049T", "XYZ1042"])
def test_open_standby_pin_needs_a_known_default(value):
    assert not standby(can(value))


def test_active_low_standby_pin():
    assert standby(can("TCAN1043", name="~{STB}"))
    assert standby(can("TCAN1043", name="nSTB", stb="STB").two("R1", "10k", "STB", "GND"))
    assert not standby(can("TCAN1043", name="~{STB}", stb="STB").two("R1", "10k", "STB", "+3V3"))


@pytest.mark.parametrize("value", ["TCAN1042", "TCAN334", "XYZ"])
def test_standby_pin_held_high_by_a_resistor(value):
    (found,) = standby(can(value, stb="STB").two("R1", "100k", "STB", "+3V3"))
    assert "R1 holds it at +3V3" in found.detail
    assert found.fix is None


def test_standby_pin_wired_to_the_supply():
    assert standby(can(stb="+3V3"))


def test_standby_pin_that_is_low_or_driven():
    assert not standby(can(stb="GND"))
    assert not standby(can(stb="STB").two("R1", "10k", "STB", "GND"))
    pulled = can(stb="STB").two("R1", "10k", "STB", "+3V3")
    assert standby(pulled)
    assert not standby(pulled.part("U2", "mcu", {"1 PA0": "STB", "2 PA1": "X", "3 PA2": "Y"}))


@pytest.mark.parametrize("ref", ["J1", "JP1", "SW1", "Q1"])
def test_standby_pin_that_something_else_may_drive(ref):
    board = can(stb="STB").two("R1", "10k", "STB", "+3V3")
    assert not standby(board.part(ref, "", {"1 A": "STB", "2 B": "GND"}))


def test_unfitted_pull_down_is_named():
    (found,) = standby(can(stb="STB").two("R1", "0R", "STB", "GND", dnp=True))
    assert "R1" in found.detail and "DNP" in found.detail
    assert found.fix is None
    assert found.confidence < 0.9


def test_unused_bus_is_left_alone():
    assert not standby(can(bus=False))


def test_only_the_channel_in_use_is_reported():
    pins = {"1 VCC power_in": "+5V", "2 GND power_in": "GND", "8 STB2 input": None}
    pins |= {"9 CANL2": None, "10 CANH2": None, "12 CANL1": "CANL", "13 CANH1": "CANH"}
    board = Builder().part("U3", "TCAN1046", pins | {"14 STB1 output": None})
    (found,) = standby(board)
    assert [x.pin for x in found.locations] == ["14"]


def test_datasheet_default_outranks_the_known_families():
    down = {"U1": table(pin("8", "STB", "input", function="Standby input, integrated pull-down"))}
    up = {"U1": table(pin("8", "STB", "input", function="Standby input, integrated pull up"))}
    assert not standby(can("TCAN1042"), down)
    (found,) = standby(can("TJA1049T"), up)
    assert found.evidence[-1].source == "part.pdf"


SD = ["CMD", "D0", "D1", "D2", "D3"]
SOCKET = dict(zip(SD, ["3 CMD", "7 DAT0", "8 DAT1", "1 DAT2", "2 DAT3/CD"], strict=True))


def card(pulled=(), wired=SD, host="STM32F446ZCTx", lib="MCU_ST_STM32F4:", **pins) -> Builder:
    board = Builder().part(
        "J1",
        "Micro_SD_Card",
        {"4 VDD power_in": "+3V3", "6 VSS power_in": "GND", "5 CLK input": "SD_CLK"}
        | {SOCKET[x]: f"SD_{x}" if x in wired else None for x in SD},
        lib_id="Connector:Micro_SD_Card",
    )
    ports = {f"{10 + i} P{i} bidirectional": f"SD_{x}" for i, x in enumerate(wired)}
    board.part("U1", host, ports | {"30 VDD power_in": "+3V3", "31 VSS": "GND"}, lib_id=lib + host)
    for i, x in enumerate(pulled):
        board.two(f"R{i + 1}", "47k", "+3V3", f"SD_{x}")
    return board


def pullups(board: Builder):
    return board.run("sd-pullup-missing")


def test_sd_card_without_pull_ups():
    board = card()
    (found,) = pullups(board)
    assert {x.pin for x in found.locations if x.ref == "J1"} == {"3", "7", "8", "1", "2"}
    assert found.severity == "warning"
    assert [e.part.value for e in found.fix.edits] == ["47k"] * 5
    repair(board, found)


def test_sd_card_with_pull_ups():
    assert not pullups(card(SD))
    assert not pullups(card(["CMD", "D0"]))  # The card pulls DAT3 up; DAT1 and 2 idle.


def test_one_missing_pull_up_is_named():
    (found,) = pullups(card(["D0", "D1", "D2", "D3"]))
    assert "CMD" in found.title and "DAT0" not in found.title
    assert len(found.fix.edits) == 1


def test_pull_up_beyond_a_series_resistor():
    board = card(["D1", "D2", "D3"])
    for i, x in enumerate(["CMD", "D0"]):
        next(p for p in board.parts[0].pins if p.net == f"SD_{x}").net = f"CARD_{x}"
        board.two(f"R{10 + i}", "33", f"SD_{x}", f"CARD_{x}")
    assert pullups(board)
    board.two("R20", "47k", "CARD_CMD", "+3V3").two("R21", "47k", "CARD_D0", "VDD_SD")
    assert not pullups(board)


def test_sd_card_in_spi_mode_is_left_alone():
    assert not pullups(card(wired=["CMD", "D0", "D3"]))


def test_processors_that_pull_up_by_themselves_are_left_alone():
    assert not pullups(card(host="BCM2711", lib="Custom:"))


@pytest.mark.parametrize("ref", ["RN1", "U9", "X1"])
def test_parts_that_may_hold_the_pull_ups(ref):
    pins = {f"{i} IO{i}": f"SD_{x}" for i, x in enumerate(SD)}
    assert not pullups(card().part(ref, "", pins))


def test_clamp_diodes_are_not_pull_ups():
    board = card()
    for i, x in enumerate(SD):
        board.two(f"D{i + 1}", "ESD9B", f"SD_{x}", "GND", lib_id="Device:D_TVS")
    assert pullups(board)


def test_unfitted_pull_ups_are_named():
    board = card()
    for i, x in enumerate(SD):
        board.two(f"R{i + 1}", "47k", "+3V3", f"SD_{x}", dnp=True)
    (found,) = pullups(board)
    assert "marked DNP" in found.detail and found.fix is None


def supply(marked=True, name="AVDD", etype="power_in", **kw) -> Builder:
    kw.setdefault("lib_id", "Sensor_ADC:X")
    pins = {"1 DVDD power_in": "+3V3", "2 GND power_in": "GND", "3 IN": "SIG"}
    board = Builder().part("U1", "chip", pins | {f"26 {name} {etype}": None}, **kw)
    board.parts[0].pins[-1].no_connect = marked
    return board.two("C1", "100nF", "+3V3", "GND")


def unpowered(board: Builder, facts=None):
    return board.run("supply-marked-unused", facts)


@pytest.mark.parametrize("name", ["AVDD", "VCC", "VDDA", "VDDIO", "VDD_2"])
def test_supply_pin_marked_no_connect(name):
    (found,) = unpowered(supply(name=name))
    assert [(x.ref, x.pin) for x in found.locations] == [("U1", "26")]
    assert found.fix is None


def test_unmarked_supply_pin_is_left_to_erc():
    assert not unpowered(supply(marked=False))


@pytest.mark.parametrize("name", ["VBAT", "VIN", "5V", "3V3", "VREF", "VBUS", "GND", "VPP"])
def test_supplies_that_may_be_left_open(name):
    assert not unpowered(supply(name=name))


def test_supply_outputs_modules_and_clamps_are_left_alone():
    assert not unpowered(supply(etype="power_out"))
    assert not unpowered(supply(lib_id="RF_Module:ESP32"))
    assert not unpowered(supply(lib_id="fab:Module_XIAO-ESP32C3"))
    assert not unpowered(supply(lib_id="Power_Protection:PRTR5V0U2X"))


def test_datasheet_rule_takes_over_when_the_pin_is_known():
    assert not unpowered(supply(), {"U1": table(pin("26", "AVDD", "power"))})


def test_symbol_alone_gives_only_a_warning():
    (found,) = unpowered(supply())
    assert found.severity == "warning"
    assert "symbol" in found.detail


def test_datasheet_makes_an_open_supply_pin_an_error():
    sheet = {"U1": table(pin("26", "AVDD", "power"))}
    assert not unpowered(supply(), sheet)
    (found,) = supply().run("required-level-floating", sheet)
    assert found.severity == "error"


def test_fact_without_a_citation_does_not_silence_the_symbol():
    assert unpowered(supply(), {"U1": table(pin("26", "AVDD", "power", cite=None))})


def twins(requirement=""):
    board = Builder().part(
        "U1", "chip", {"1 VDD power_in": "+3V3", "2 VDD power_in": None, "3 GND": "GND"}
    )
    board.parts[0].pins[1].no_connect = True
    board.two("C1", "100nF", "+3V3", "GND")
    rows = [pin(n, "VDD", "power", requirement=requirement) for n in "12"]
    return board, {"U1": table(*rows)}


def test_connected_pin_of_the_same_name_is_enough_without_a_datasheet():
    board, _ = twins()
    assert not unpowered(board)


@pytest.mark.parametrize(
    ("requirement", "severity"),
    [("", "warning"), ("All VDD pins must be connected to the supply.", "error")],
)
def test_datasheet_that_asks_for_every_supply_pin(requirement, severity):
    board, sheet = twins(requirement)
    (found,) = board.run("required-level-floating", sheet)
    assert found.severity == severity


@pytest.mark.parametrize("name", ["VCAP_1", "VREG", "BYP", "VCCD", "VDDCORE", "VDD/VCAP", "REGOUT"])
def test_internal_regulator_pins_are_left_alone(name):
    assert not unpowered(supply(name=name))


@pytest.mark.parametrize("main", ["VM", "PVDD", "VIN"])
def test_logic_supply_made_by_the_chip_itself(main):
    board = supply(name="DVDD")
    board.parts[0].pins[0].name = main
    assert not unpowered(board)
