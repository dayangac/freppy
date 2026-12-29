import pytest

from freppy.author.symbols import symbol_dirs
from freppy.features.swap.compare import Swap
from freppy.features.swap.make import same_pads
from freppy.features.swap.model import Ask
from tests.features.swap.boards import C6, R6, SOT23, SOT223, design, part, supply

pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")
L = "Regulator_Linear:"
AMS = "input to 15V, dropout 1.3V"


def ask(board=None, **more):
    swap = Swap(board or supply(), {}, Ask(**more))
    return swap.result(same_pads(swap))


def why(found):
    return [r.text for r in found.reasons if r.state in {"bad", "open"}]


@pytest.mark.parametrize(
    "more",
    [
        {"ref": "R1", "value": "1k 1%"}, {"ref": "R1", "value": "1k", "footprint": R6},
        {"ref": "C1", "value": "10uF 16V X7R"}, {"ref": "C2", "value": "100nF 25V X7R", "footprint": C6},
        {"ref": "U1", "part": L + "AZ1117-3.3", "facts": AMS}, {"ref": "U1", "part": L + "LD1117S33TR_SOT223", "facts": AMS + ", 1A"},
        {"ref": "D1", "value": "Green", "footprint": "LED_SMD:LED_0603_1608Metric"}, {"ref": "D2", "part": "Diode:1N4148WS"},
    ],
)  # fmt: skip
def test_right_swaps(more):
    found = ask(**more)
    assert found.state == "yes", why(found)
    assert found.headline == "No fault found." and "Not compared" in found.not_compared
    assert found.can_make and all(p.state == "yes" and p.why for p in found.pairs)


@pytest.mark.parametrize(
    "more",
    [
        {"ref": "R1", "value": "10k"}, {"ref": "R1", "value": "1M"}, {"ref": "R1", "value": "1k NTC"}, {"ref": "R1", "value": "1uH"},
        {"ref": "C1", "value": "10uF 4V"}, {"ref": "C1", "value": "1uF 25V"},
        {"ref": "U1", "part": L + "AMS1117-5.0", "facts": AMS}, {"ref": "U1", "part": L + "AZ1117-3.3", "facts": "input to 4V, dropout 1V"},
        {"ref": "U1", "part": L + "AZ1117-3.3", "facts": "input to 15V, dropout 2V"},
        # The same order code does not outweigh what a person states about it.
        {"ref": "U1", "value": "AMS1117-3.3", "facts": "input to 4V"},
        {"ref": "Q1", "part": "Transistor_FET:BSS84"}, {"ref": "Q1", "part": "Transistor_BJT:BC817"},
        {"ref": "D2", "part": "Diode:BZT52Bxx", "value": "BZT52B5V1"},
        # The order code of the old part with the symbol of another one.
        {"ref": "D2", "part": "Device:D_Zener", "value": "1N4148W"},
 {"ref": "D1", "part": "Diode:1N4148W"},
        {"ref": "J2", "footprint": "Connector_JST:JST_XH_B3B-XH-A_1x03_P2.50mm_Vertical"},
        {"ref": "J2", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
        {"ref": "R1", "value": "1k", "footprint": C6},
    ],
)  # fmt: skip
def test_wrong_swaps(more):
    found = ask(**more)
    assert found.state == "no"
    assert not found.can_make and found.headline in why(found)


@pytest.mark.parametrize(
    ("more", "word"),
    [
        ({"ref": "C1", "value": "10uF"}, "same part"),
        ({"ref": "R9", "value": "1k"}, "no part R9"),
        ({"ref": "U1", "part": "Nope:Nope"}, "no footprint"),
        ({"ref": "U1", "part": "../../etc:passwd"}, "no library part"),
        ({"ref": "U1", "value": "X", "facts": "it fits"}, "not understood"),
        ({"ref": "U1", "value": "X", "pins": "GND"}, "not understood"),
    ],
)  # fmt: skip
def test_refused(more, word):
    with pytest.raises(ValueError, match=word):
        ask(**more)


@pytest.mark.parametrize(
    ("more", "word"),
    [
        ({"ref": "C1", "value": "10uF", "footprint": C6}, "Which voltage"),
        ({"ref": "C1", "value": "10uF 6.3V"}, "little room"),
        ({"ref": "C1", "value": "10uF 6.3V", "footprint": "Capacitor_Tantalum_SMD:CP_EIA-3216-18_Kemet-A"}, "Tantalum"),
        ({"ref": "C1", "value": "10uF 16V Y5V"}, "Y5V"),
        ({"ref": "U1", "part": L + "AZ1117-3.3"}, "highest input voltage"),
        ({"ref": "U1", "part": L + "AMS1117", "facts": AMS}, "ADJ"),
        ({"ref": "U1", "value": "NCP1117ST33"}, "which pin has which number"),
        ({"ref": "U1", "value": "AMS1117-3.3", "footprint": "Package_TO_SOT_SMD:SOT-89-3"}, "which pin has which number"),
        ({"ref": "Q1", "part": "Transistor_FET:BS170", "footprint": SOT23}, "pin numbers may be others"),
        ({"ref": "Q1", "part": "Transistor_FET:2N7002K"}, "gate voltage"),
        ({"ref": "D1", "value": "Blue"}, "blue"),
        ({"ref": "D2", "part": "Diode:BAV99"}, "one diode"),
        ({"ref": "R1", "value": "1k", "facts": "0.001W"}, "0.001"),
        ({"ref": "R1", "value": "1k", "footprint": "Resistor_SMD:R_Array_Convex_4x0603"}, "cannot be told"),
        ({"ref": "J1", "value": "Barrel jack", "footprint": "Connector_BarrelJack:BarrelJack_Horizontal"}, "plug"),
    ],
)  # fmt: skip
def test_what_cannot_be_known(more, word):
    if word == "0.001":
        word = "heat"
    found = ask(**more)
    assert found.state != "yes"
    assert any(word in t for t in why(found)), why(found)


def test_a_missing_order_code_detail_is_not_skipped():
    board = supply()
    r1 = next(p for p in board.parts if p.ref == "R1")
    r1.mpn = "RT0603BRD071KL"
    found = ask(board, ref="R1", value="1k 5%")
    assert found.state == "unknown" and "RT0603BRD071KL" in found.headline
    assert ask(board, ref="R1", value="1k 0.1%", old_facts="0.1%").state == "yes"
    assert ask(board, ref="R1", value="1k 5%", old_facts="0.1%").state == "no"


def polar(plus, minus):
    return design(
        part("J1", "5V", "Connector_Generic:Conn_01x02",
             "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", ["+5V", "GND"], (5, 8)),
        part("C1", "10uF", "Device:C", "Capacitor_SMD:C_1206_3216Metric", [plus, minus], (12, 8)),
        part("R1", "1k", "Device:R", R6, ["+5V", "MID"], (20, 8)), part("R2", "1k", "Device:R", R6, ["MID", "GND"], (20, 14)),
    )  # fmt: skip


def test_the_plus_side_goes_to_the_higher_net():
    new = {"ref": "C1", "value": "10uF 25V", "footprint": "Capacitor_SMD:CP_Elec_4x5.4"}
    for ends in (["+5V", "GND"], ["GND", "+5V"]):
        found = ask(polar(*ends), **new)
        assert found.state == "unknown"  # another sort of capacitor
        assert {p.name: p.net for p in found.pairs} == {"+": "+5V", "-": "GND"}
    found = ask(polar("MID", "+5V"), **new)
    assert "which net is the higher one" in " ".join(why(found))


def test_a_polarised_part_on_the_wrong_side_is_found():
    board = polar("GND", "+5V")
    c1 = next(p for p in board.parts if p.ref == "C1")
    c1.lib_id, c1.pins = "Device:C_Polarized", c1.pins
    found = ask(board, ref="C1", value="10uF 25V")
    assert found.state == "no" and "lower net" in found.headline


def test_an_amplifier_does_not_reach_its_supply():
    nets = ["GATE", "A", "B", "GND", "C", "D", "E", "+5V"]
    board = design(
        part("U1", "LM358", "Amplifier_Operational:LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", nets, (10, 10)),
        part("Q1", "2N7002", "Transistor_FET:2N7002", SOT23, ["GATE", "GND", "OUT"], (20, 10)),
        part("R1", "1k", "Device:R", R6, ["+5V", "OUT"], (26, 10)),
    )  # fmt: skip
    found = ask(board, ref="Q1", part="Transistor_FET:2N7002K", facts="gate 4.5V")
    assert found.state == "unknown" and "U1" in found.headline


def test_the_library_filter_alone_does_not_choose_a_package_with_more_pins():
    board = design(
        part("U1", "AP2112K-3.3", L + "AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5", ["+5V", "GND", "+5V", None, "+3V3"]),
        part("R1", "1k", "Device:R", R6, ["+3V3", "GND"], (20, 10)), part("R2", "1k", "Device:R", R6, ["+5V", "GND"], (20, 20)),
    )  # fmt: skip
    found = ask(board, ref="U1", part=L + "MCP1700x-330xxTT")
    assert found.new_footprint == SOT23
    assert {p.name: p.net for p in found.pairs} == {"GND": "GND", "VO": "+3V3", "VI": "+5V"}


def test_typed_pins_move_the_nets():
    found = ask(ref="U1", value="LDO33", footprint=SOT223, pins="1 VI, 2 GND, 3 VO")
    assert {p.number: p.net for p in found.pairs} == {"1": "+5V", "2": "GND", "3": "+3V3"}
    assert found.same_pads is False


@pytest.mark.parametrize("name", ["D_Zener", "D_Schottky", "DIAC", "D_Tunnel", "D_Unitunnel", "D"])
def test_a_general_symbol_does_not_take_the_old_order_code(name):
    assert ask(ref="D2", part=f"Device:{name}").state != "yes"
    assert ask(ref="D2", part=f"Device:{name}", value="1N4148W").state != "yes"


def test_ceramic_instead_of_electrolytic_is_not_taken_for_the_same():
    c1 = part(
        "C1",
        "100uF",
        "Device:C_Polarized",
        "Capacitor_THT:CP_Radial_D6.3mm_P2.50mm",
        ["+5V", "GND"],
        (12, 8),
    )
    board = design(c1, part("R1", "1k", "Device:R", R6, ["+5V", "GND"], (24, 8)))
    found = ask(board, ref="C1", value="100uF 16V", footprint="Capacitor_SMD:C_1206_3216Metric")
    assert found.state == "unknown" and "ceramic" in found.headline
    found = ask(
        board, ref="C1", value="100uF 25V", footprint="Capacitor_THT:CP_Radial_D8.0mm_P3.50mm"
    )
    assert found.state == "yes", why(found)


def test_a_looser_resistor_needs_a_word_about_the_old_one():
    found = ask(ref="R1", value="1k 5%")
    assert found.state == "unknown" and "5 %" in found.headline
    assert ask(ref="R1", value="1k 5%", old_facts="5%").state == "yes"


@pytest.mark.parametrize(("nets", "state"), [(["A", "B"], "unknown"), (["+5V", "GND"], "yes")])
def test_a_filter_capacitor_is_not_taken_for_a_supply_one(nets, state):
    ends = [
        part("R1", "1k", "Device:R", R6, ["+5V", "A"], (24, 8)),
        part("R2", "1k", "Device:R", R6, ["B", "GND"], (24, 16)),
    ]
    board = design(part("C1", "3n9", "Device:C", C6, nets, (12, 8)), *ends)
    assert ask(board, ref="C1", value="3n9 50V X7R").state == state
    assert ask(board, ref="C1", value="3n9 50V C0G").state == "yes"


def test_a_smaller_ceramic_case_loses_more():
    board = supply(c1="10uF")
    tight = ask(board, ref="C1", value="10uF 10V X5R", footprint=C6)
    assert tight.state == "unknown" and "lose more of its value" in tight.headline


@pytest.mark.parametrize(
    ("more", "word"),
    [
        ({"value": "XYZ1234"}, "footprint of XYZ1234 is not stated"),
        ({"value": "5V", "facts": "0.1A"}, "0.1A"),
        ({"value": "5V", "facts": "input to 1V"}, "input to 1V"),
        ({"value": "5V", "pins": "1 GND, 2 +5V"}, "names"),
    ],
)
def test_nothing_said_about_a_connector_is_ignored(more, word):
    found = ask(ref="J1", **more)
    assert found.state == "unknown" and any(word in t for t in why(found)), why(found)


def test_a_rating_that_no_rule_uses_is_told():
    found = ask(ref="R1", value="1k 1%", facts="dropout 1V")
    assert found.state == "unknown" and "dropout 1V" in found.headline
    assert ask(ref="R1", value="1k 1%", facts="0.1W").state == "yes"


def test_an_assumed_footprint_is_told():
    texts = [r.text for r in ask(ref="R1", value="1k 1%").reasons]
    assert any("is not stated" in t and "R_0805" in t for t in texts)
    texts = [
        r.text
        for r in ask(ref="R1", value="1k 1%", footprint="Resistor_SMD:R_0805_2012Metric").reasons
    ]
    assert "The same pads as before." in texts


def test_same_pads():
    assert ask(ref="R1", value="1k 1%").same_pads is True
    assert ask(ref="U1", part=L + "AZ1117-3.3", facts=AMS).same_pads is True
    assert ask(ref="R1", value="1k", footprint=R6).same_pads is False


def test_the_design_is_not_changed():
    board = supply()
    before = board.model_dump_json()
    ask(board, ref="U1", part=L + "AZ1117-3.3", facts=AMS)
    ask(board, ref="R1", value="1k", footprint=R6)
    assert board.model_dump_json() == before


def test_a_circuit_without_a_board_is_compared_but_not_made():
    board = supply().model_copy(update={"board": None})
    found = ask(board, ref="R1", value="1k 1%")
    assert found.state == "yes" and found.same_pads is None and not found.can_make
