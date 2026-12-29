import pytest
from checks_helpers import Builder, facts, pin, repair, table

LDO = {"1 VIN": "+5V", "2 GND": "GND", "3 VOUT": "+3V3"}


def board(numbers, **kw):
    b = Builder(**kw).part("U1", "LDO", LDO).two("C1", "1u", "+5V", "GND")
    b.two("C2", "1u", "+3V3", "GND")
    for i, number in enumerate(numbers):
        b.pad("U1", number, i)
    return b


def test_pin_without_pad():
    (found,) = board(["1", "2", "4"]).run("pin-pad-mismatch")
    assert found.locations[0].pin == "3"
    assert "U1 pin 3 (VOUT)" in found.title


def test_diode_letters_against_numbers():
    b = Builder().part("D1", "1N4148", {"A A": "X", "K K": "+5V"}).two("R1", "1k", "X", "GND")
    b.two("R2", "1k", "+5V", "GND").pad("D1", "1", 0).pad("D1", "2", 1)
    assert len(b.run("pin-pad-mismatch")) == 1


def test_matching_pads_and_mounting_tabs_are_clean():
    assert board(["1", "2", "3", "MP", ""]).run("pin-pad-mismatch") == []


def test_unconnected_pin_and_foreign_numbering_are_quiet():
    b = Builder().part("U1", "X", {"1 A": "GND", "9 NC": None}).pad("U1", "1", 0)
    assert b.run("pin-pad-mismatch") == []
    assert board(["pin1", "pin2"], format="tscircuit").run("pin-pad-mismatch") == []


def test_thermal_pad_without_pin_is_only_information():
    b = board(["1", "2", "3", "4"])
    b.pads[-1].width = b.pads[-1].height = 3
    # A mounting or shield pad: nothing says that it matters.
    assert b.run("pin-pad-mismatch") == []
    b.parts[0].footprint = "Package_DFN_QFN:QFN-3-1EP"
    (found,) = b.run("pin-pad-mismatch")
    assert found.severity == "info"
    assert found.confidence < 0.7


def test_ground_pin_on_supply_and_supply_pin_on_ground():
    b = Builder().part("U1", "X", {"1 VCC": "GND", "2 GND": "+3V3", "3 OUT": "N"})
    (found,) = b.run("power-pin-wrong-rail")
    assert {loc.pin for loc in found.locations} == {"1", "2"}
    b.two("C1", "100nF", "+3V3", "GND")
    repair(b, found)


def test_supply_pin_alone_on_ground_has_no_fix():
    (found,) = Builder().part("U1", "X", {"1 VCC": "GND"}).run("power-pin-wrong-rail")
    assert found.fix is None


def test_wrong_rail_near_misses():
    # An inverting buck-boost puts its GND pin on the negative output.
    assert Builder().part("U1", "X", {"1 GND": "-5V"}).run("power-pin-wrong-rail") == []
    # A dual-supply level shifter may ground the unused side.
    b = Builder().part("U1", "X", {"1 VCCA": "+3V3", "2 VCC": "GND"})
    assert b.run("power-pin-wrong-rail") == []
    b = Builder().part("U1", "X", {"1 VDD": "GND"})
    sheet = facts({"1": "VDD"}, needs={"1": "Connect to GND when unused"})
    assert b.run("power-pin-wrong-rail", {"U1": sheet}) == []


def test_floating_enable():
    b = Builder().part("U1", "X", {"1 EN": None, "2 GND": "GND"})
    sheet = facts({"1": "EN"}, needs={"1": "Do not leave this pin floating"})
    (found,) = b.run("required-level-floating", {"U1": sheet})
    assert "floating" in found.title
    assert found.evidence[1].page == 4


def test_floating_with_only_a_dnp_resistor():
    b = Builder().part("U1", "X", {"1 EN": "EN"}).two("R1", "10k", "EN", "+3V3", dnp=True)
    sheet = facts({"1": "EN"}, needs={"1": "Must be pulled high for normal operation"})
    (found,) = b.run("required-level-floating", {"U1": sheet})
    assert "R1" in found.detail


def test_level_present_or_not_needed_is_quiet():
    pulled = Builder().part("U1", "X", {"1 EN": "EN"}).two("R1", "10k", "EN", "+3V3")
    need = {"U1": facts({"1": "EN"}, needs={"1": "Must be pulled high"})}
    assert pulled.run("required-level-floating", need) == []
    bare = Builder().part("U1", "X", {"1 EN": None})
    assert bare.run("required-level-floating") == []
    for text in (
        "Tie high to enable. Internal pull-up; may be left floating",
        "If unused, leave unconnected or connect to GND",
        "Connect a 10 nF capacitor to ground",
        "Can be left open",
    ):
        sheet = {"U1": facts({"1": "EN"}, needs={"1": text})}
        assert bare.run("required-level-floating", sheet) == [], text


def test_pull_fix_for_floating_pin():
    pins = {"1 EN": None, "2 GND": "GND", "3 VDD": "+3V3"}
    b = Builder().part("U1", "X", pins).two("C1", "100nF", "+3V3", "GND")
    sheet = {"U1": facts({"1": "EN"}, needs={"1": "Must be pulled high for normal operation"})}
    (found,) = b.run("required-level-floating", sheet)
    repair(b, found, sheet)
    either = {"U1": facts({"1": "EN"}, needs={"1": "Pull high to run or pull low to boot"})}
    assert b.run("required-level-floating", either)[0].fix is None


def test_footprint_name_shows_too_few_pads_without_a_board():
    def chip(footprint, last, **kw):
        b = Builder(**kw).part("U1", "X", {"1 A": "GND", f"{last} B": "N"}, footprint=footprint)
        return b.two("R1", "1k", "N", "GND").run("pin-pad-mismatch")

    assert len(chip("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 9)) == 1
    assert len(chip("Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical", 11)) == 1
    assert chip("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm", 33) == []
    assert chip("Package_SO:MSOP-12-16_3x4mm_P0.5mm", 16) == []
    assert chip("Package_TO_SOT_SMD:TO-252-2", 3) == []
    assert chip("Custom:thing", 99) == []


def test_open_supply_pin():
    b = Builder().part("U1", "X", {"1 VDD passive": None, "2 GND": "GND", "3 VDD": "+3V3"})
    b.two("C1", "100nF", "+3V3", "GND")
    power = [pin("1", "VDD", "power"), pin("2", "GND", "power"), pin("3", "VDD", "power")]
    (found,) = b.run("required-level-floating", {"U1": table(*power)})
    assert found.title == "U1 pin 1 (VDD) is not connected"
    power[0].requirement = "May be left open if the analog block is unused"
    assert b.run("required-level-floating", {"U1": table(*power)}) == []


@pytest.mark.parametrize(
    ("need", "count"),
    [
        ("If an open drain host drives D, use an external pull-up of 1k to 10k.", 0),
        ("If used, tie to the split termination; if not used, it can be left floating.", 0),
        ("When unused, tie to GND.", 1),
        ("This pin must not be left floating.", 1),
    ],
)
def test_conditional_demands(need, count):
    b = Builder().part("U1", "X", {"1 D": None})
    sheet = {"U1": facts({"1": "D"}, needs={"1": need})}
    assert len(b.run("required-level-floating", sheet)) == count


def test_an_open_output_is_not_floating():
    b = Builder().part("U1", "X", {"1 REF": None})
    ref = pin("1", "REF", "output", requirement="Connect to ground through the load")
    assert b.run("required-level-floating", {"U1": table(ref)}) == []


def test_wording_from_real_sheets_that_lets_a_pin_float():
    def run(text):
        b = Builder().part("U1", "A", {"1 X": None, "2 GND": "GND"})
        return b.run("required-level-floating", {"U1": table(pin("1", "X", requirement=text))})

    assert run("Connect only to GND or leave floating; no other voltage.") == []
    assert run("GPIO0 default weak pull-up (1); SPI Boot when GPIO0=1.") == []
    assert len(run("Do not tie to VDD or leave floating.")) == 1
    assert len(run("Add a weak pull-up to VDD.")) == 1


@pytest.mark.parametrize(
    "text",
    [
        "IO0 has a weak pull-up by default (1, SPI Boot). Change levels with an external pull-down.",
        "GPIO0 defaults to weak pull-up, bit value 1.",
        (
            "GPIO0 has a weak pull-up by default (1 = SPI Boot). Use an external pull-down or other "
            "control for Joint Download Boot."
        ),
        "Soldering the EPAD to the ground of the base board is not a must. Connect to ground.",
    ],
)
def test_default_pull_wordings_from_repeated_real_runs(text):
    b = Builder().part("U1", "A", {"1 X": None, "2 GND": "GND"})
    sheet = table(pin("1", "X", requirement=text))
    assert b.run("required-level-floating", {"U1": sheet}) == []


def chip_on(pads, count=8, kind="U1", names=None, **kw):
    pins = {f"{n} {(names or {}).get(n, f'IO{n}')}": f"N{n}" for n in range(1, count + 1)}
    b = Builder().part(kind, "CHIP", pins, **kw)
    for n, size in pads.items():
        b.pad(kind, str(n), n, size=size)
    return b


def test_hidden_no_connect_pins_are_not_reported():
    b = chip_on({n: 1 for n in range(1, 9)})
    b.parts[0].pins = [p for p in b.parts[0].pins if p.number not in {"1", "5"}]
    assert b.run("pin-pad-mismatch") == []


def test_one_small_pad_past_the_last_pin_is_an_omitted_pin():
    assert chip_on({n: 1 for n in range(1, 10)}).run("pin-pad-mismatch") == []


def test_extra_pads_count_only_with_a_reason():
    b = chip_on({n: 1 for n in range(1, 13)})
    assert b.run("pin-pad-mismatch") == []
    sheet = {"U1": table(pin("9", "GND", "power"), pin("10", "NC", "nc"))}
    (found,) = b.run("pin-pad-mismatch", sheet)
    assert found.severity == "warning"
    assert "GND" in found.detail and found.locations[1].pin == "9"
    # Copper of a net ends on pad 12.
    (found,) = b.track("N1", 0.2, 0, 12).run("pin-pad-mismatch")
    assert "N1" in found.detail and found.locations[1].pin == "12"


def test_exposed_pad_wired_on_the_board_only():
    b = chip_on({n: 1 for n in range(1, 9)} | {9: 3}, footprint="QFN")
    assert len(b.run("pin-pad-mismatch")) == 1
    b.pads[-1].net = "GND"
    assert b.run("pin-pad-mismatch") == []


def test_same_part_used_often_gives_one_finding():
    b = chip_on({n: 1 for n in range(1, 9)} | {9: 3}, footprint="QFN")
    b.part("U2", "CHIP", {f"{n} IO{n}": f"M{n}" for n in range(1, 9)}, footprint="QFN")
    for n in range(1, 10):
        b.pad("U2", str(n), n, size=3 if n == 9 else 1)
    (found,) = b.run("pin-pad-mismatch")
    assert {x.ref for x in found.locations} == {"U1", "U2"}


def test_shell_pins_that_share_one_pad_number():
    pins = {f"{n} CAGE": "GND" for n in range(1, 5)}
    b = Builder().part("Cage1", "SFP", pins).two("C1", "1u", "GND", "+5V").pad("Cage1", "2", 0)
    assert b.run("pin-pad-mismatch") == []
    b = Builder().part("U1", "CHIP", pins).two("C1", "1u", "GND", "+5V").pad("U1", "2", 0)
    assert len(b.run("pin-pad-mismatch")) == 1
