import math

import pytest
from bringup_board import REGULATOR, chip, design, facts, limit, part, two, usual

from freppy.features.bringup.judge import first_problem, judge
from freppy.features.bringup.sheet import make_sheet


def step(sheet, name):
    return next(s for s in sheet.steps if s.id == name)


def kinds(sheet):
    return {h.kind for h in sheet.hazards}


def test_the_groups_come_in_the_order_of_a_careful_test():
    order = ["look", "resistance", "power", "supplies", "control", "program", "signals"]
    seen = [order.index(s.group) for s in make_sheet(usual(), {}).steps]
    assert seen == sorted(seen)
    assert set(seen) >= {0, 1, 2, 3, 5, 6}


def test_a_supply_says_where_to_touch_and_where_the_number_comes_from():
    s = step(make_sheet(usual(), {}), "supplies:+3V3")
    assert s.expect.value == 3.3
    assert s.expect.value_from == "the net name"
    assert s.expect.low is None
    assert "No tolerance is known" in s.why
    assert s.places[0].net == "+3V3"
    assert s.places[0].x is not None
    assert s.black.net == "GND"
    assert "Made by U2 from +5V" in s.do


def test_the_range_comes_from_the_datasheet_with_its_page():
    known = facts(limits=[limit("Supply voltage VDD recommended operating", 2.0, 3.6, "VDD")])
    s = step(make_sheet(usual(), known), "supplies:+3V3")
    assert (s.expect.low, s.expect.high) == (2.0, 3.6)
    assert "page 7" in s.expect.range_from
    assert [c.page for c in s.cites] == [7]


def test_an_unknown_supply_gets_no_invented_voltage():
    board = design(
        part("J1", "Battery", {"1": ("Pin_1", "VM"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02"),
        part("U1", "DRV8833", {"1": ("VM", "VM", "power_in"), "2": ("GND", "GND", "power_in"), "3": ("OUT", "OUT")}),
    )  # fmt: skip
    sheet = make_sheet(board, {})
    s = step(sheet, "supplies:VM")
    assert s.known == "unknown"
    assert s.expect.value is s.expect.low is s.expect.high is None
    assert "voltage is not known" in step(sheet, "power:J1.1").do


def test_the_resistors_give_an_upper_limit_for_the_resistance():
    board = design(
        part("J1", "IN", {"1": ("Pin_1", "+12V"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02"),
        two("R1", "10k", "+12V", "MID"),
        two("R2", "10k", "MID", "GND"),
        two("R3", "20k", "+12V", "GND"),
    )
    s = step(make_sheet(board, {}), "resistance:+12V")
    assert s.expect.high == pytest.approx(10_000)
    assert judge(s, 9_000).state == "ok"
    assert judge(s, 2).look[0].when == "low"
    assert judge(s, 50_000).state == "outside"


def test_led_directions_are_told_from_the_circuit():
    lit = step(make_sheet(usual(), {}), "signals:led:D1")
    assert "U1 pin 5 (PA5) is high" in lit.do
    turned = design(
        chip(PA5="LED"),
        part("D1", "LED", {"1": ("K", "LED"), "2": ("A", "GND")}, "Device:LED"),
        two("R1", "1k", "+3V3", "X"),
    )
    s = step(make_sheet(turned, {}), "signals:led:D1")
    assert s.danger
    assert "wrong way round" in s.do


def test_an_i2c_line_without_pull_up_has_no_expected_level():
    board = design(
        chip(PB6="SCL", PB7="SDA"),
        part("J1", "I2C", {"1": ("Pin_1", "SCL"), "2": ("Pin_2", "SDA")}),
    )
    s = step(make_sheet(board, {}), "signals:SCL")
    assert s.known == "unknown"
    assert s.expect is None
    assert step(make_sheet(usual(), {}), "signals:SCL").expect.value == 3.3


def test_a_can_line_is_not_called_a_serial_port():
    transceiver = {"1": ("TXD", "CAN_TX", "input"), "4": ("RXD", "CAN_RX", "output"), "7": ("CANH", "CANH"),
                   "6": ("CANL", "CANL"), "2": ("GND", "GND"), "3": ("VCC", "+3V3")}  # fmt: skip
    board = design(
        chip(PB8="CAN_RX", PB9="CAN_TX"),
        part("U3", "TJA1051", transceiver),
        two("R9", "120", "CANH", "CANL"),
    )
    sheet = make_sheet(board, {})
    assert not [s.title for s in sheet.steps if "serial" in s.title]
    assert step(sheet, "signals:CANH").expect.high == pytest.approx(120)


def test_a_reading_that_is_wrong_names_parts_and_nets():
    sheet = make_sheet(usual(), {})
    s = step(sheet, "supplies:+3V3")
    low = judge(s, 0.4)
    assert low.state == "far"
    assert "freppy's own" in low.text
    assert {"U2", "+5V"} <= {x for l in low.look for x in [*l.refs, *l.nets]}
    assert all(x.when == "high" for x in judge(s, 5.0).look)
    assert judge(s, 3.28).state == "ok"
    assert first_problem(sheet, {"supplies:+5V": 1.0, "supplies:+3V3": 0.2}) == "supplies:+5V"


@pytest.mark.parametrize("value", [math.nan, math.inf, 1e20])
def test_a_reading_must_be_a_real_number(value):
    with pytest.raises(ValueError, match="not a value"):
        judge(step(make_sheet(usual(), {}), "supplies:+3V3"), value)


def test_the_limits_of_the_datasheet_win_over_the_rough_one():
    known = facts(limits=[limit("Supply voltage VDD recommended operating", 3.25, 3.35, "VDD")])
    s = step(make_sheet(usual(), known), "supplies:+3V3")
    assert judge(s, 3.2).state == "outside"
    assert "Below 3.25 V" in judge(s, 3.2).text


def test_mains_makes_every_live_step_dangerous():
    board = design(
        part("J1", "230V", {"1": ("Pin_1", "AC_L"), "2": ("Pin_2", "AC_N")}, "Connector:Conn_01x02"),
        part("PS1", "HLK-PM03", {"1": ("AC/L", "AC_L"), "2": ("AC/N", "AC_N"), "3": ("-Vo", "GND"), "4": ("+Vo", "+3V3", "power_out")}),
        chip(PA0="A"),
    )  # fmt: skip
    sheet = make_sheet(board, {})
    assert "mains" in kinds(sheet)
    live = [s for s in sheet.steps if s.group in {"supplies", "control", "signals"}]
    assert live
    assert all(s.danger for s in live)
    assert not [s for s in sheet.steps if "current limit to J1" in s.do]


@pytest.mark.parametrize(
    ("value", "warned"),
    [("CR2032", True), ("LiPo 1S", True), ("MCP73831", True), ("AA holder", False)],
)
def test_lithium_is_named(value, warned):
    board = design(
        part("BT1", value, {"1": ("+", "+BATT"), "2": ("-", "GND")}, "Device:Battery_Cell")
    )
    assert ("lithium" in kinds(make_sheet(board, {}))) is warned


def test_a_linear_regulator_gets_its_heat_and_a_switching_one_does_not():
    assert "170 mW" in next(h.text for h in make_sheet(usual(), {}).hazards if h.kind == "hot")
    board = design(
        part("J1", "IN", {"1": ("Pin_1", "+5V"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02"),
        part("U2", "TPS62203", REGULATOR, "Regulator_Switching:TPS62203DBV"),
    )
    assert "hot" not in kinds(make_sheet(board, {}))


def test_neighbours_that_solder_can_join_are_named():
    board = usual()
    for p in board.board.pads:
        if p.ref == "J1" and p.number == "2":
            p.x -= 0.6
    s = step(make_sheet(board, {}), "look:bridges")
    assert "J1" in s.places[0].ref
    assert "0.24 mm apart" in s.places[0].note


def test_a_board_that_is_older_than_the_circuit_is_reported():
    board = usual()
    next(p for p in board.board.pads if p.ref == "J2" and p.number == "3").net = "SCL"
    s = step(make_sheet(board, {}), "look:differs")
    assert [(p.ref, p.pin) for p in s.places] == [("J2", "3")]
    assert not [s for s in make_sheet(usual(), {}).steps if s.id == "look:differs"]


def test_a_schematic_alone_still_gives_a_sheet():
    sheet = make_sheet(usual(board=False), {})
    assert step(sheet, "supplies:+3V3").places[0].x is None
    assert any("no board file" in m for m in sheet.missing)


def test_parts_that_are_not_fitted_are_left_out():
    board = usual()
    board.part("R1").dnp = True
    sheet = make_sheet(board, {})
    assert step(sheet, "signals:SCL").expect is None
    assert any("R1" in m for m in sheet.missing)


def test_ids_are_unique_and_an_empty_design_works():
    ids = [s.id for s in make_sheet(usual(), {}).steps]
    assert len(ids) == len(set(ids))
    assert make_sheet(design(), {}).missing
