import json
from pathlib import Path

import pytest
from checks_helpers import Builder, pin, repair, table

from freppy.checks import run_checks
from freppy.models import PartFacts, PinFact

FIXTURES = Path(__file__).parent / "fixtures"
SHEET = PartFacts.model_validate(json.loads((FIXTURES / "tps62160.json").read_text()))
SHEETS = {"U1": SHEET}
# From the KiCad symbols TPS62160DSG and TPS62161DSG.
ADJUSTABLE = (
    "1A Step-Down Converter with DCS-Control, adjustable output, 3-17V input voltage, WSON-8"
)
FIXED = "1A Step-Down Converter with DCS-Control, fixed 1.8V output, 3-17V input voltage, WSON-8"


def buck(fb="GND", rail="+3V3", about=ADJUSTABLE, value="TPS62160DSG", pg=None, caps=("C1", "C2")):
    pins = {
        "1 PGND": "GND", "2 VIN": "+12V", "3 EN": "+12V", "4 AGND": "GND", "5 FB": fb,
        "6 VOS": rail, "7 SW": "SW", "8 PG": pg, "9 PAD": "GND",
    }  # fmt: skip
    b = Builder().part("U1", value, pins, fields={"Description": about} if about else {})
    b.two("L1", "2.2uH", "SW", rail)
    if "C1" in caps:
        b.two("C1", "10uF", "+12V", "GND")
    if "C2" in caps:
        b.two("C2", "22uF", rail, "GND")
    if fb == "FB":
        b.two("R1", "1.21M", rail, "FB").two("R2", "383k", "FB", "GND")
    return b


def test_adjustable_feedback_on_ground_is_an_error():
    b = buck()
    (found,) = b.run("feedback-tied", SHEETS)
    assert found.severity == "error"
    assert {x.pin for x in found.locations} == {"5"}
    assert "+12V" in found.detail
    repair(b, found, SHEETS)


def test_no_fix_without_a_target_voltage():
    (found,) = buck(rail="VOUT").run("feedback-tied", SHEETS)
    assert found.severity == "error"
    assert found.fix is None


def test_adjustable_feedback_on_another_rail_or_through_0r():
    (found,) = buck(fb="+12V").run("feedback-tied", SHEETS)
    assert found.severity == "error"
    (found,) = buck(fb="N1").two("R9", "0R", "N1", "GND").run("feedback-tied", SHEETS)
    assert found.severity == "error"
    assert found.fix is None


def test_feedback_that_is_not_a_fault():
    assert buck(fb="FB").run("feedback-tied", SHEETS) == []
    # Unity feedback: the output runs at the reference.
    assert buck(fb="+3V3").run("feedback-tied", SHEETS) == []
    assert buck(fb=None).run("feedback-tied", SHEETS) == []
    assert buck().run("feedback-tied") == []


def test_fixed_version_is_quiet():
    assert buck(about=FIXED, value="TPS62161DSG").run("feedback-tied", SHEETS) == []
    assert buck(about=None, value="TPS6216-3.3").run("feedback-tied", SHEETS) == []


@pytest.mark.parametrize(
    ("about", "value"),
    [
        (None, "TPS62160DSG"),
        ("Step-down converter, fixed frequency 2.2MHz", "TPS62160DSG"),
        ("Step-down converter, adjustable output or fixed 3.3V output", "TPS62160DSG"),
    ],
)
def test_unknown_version_is_a_warning(about, value):
    (found,) = buck(about=about, value=value).run("feedback-tied", SHEETS)
    assert found.severity == "warning"
    assert found.fix is None


def test_description_of_a_different_part_is_not_evidence():
    b = buck(value="TPS62161DSG")
    b.parts[0].lib_id = "Regulator_Switching:TPS62160DSG"
    (found,) = b.run("feedback-tied", SHEETS)
    assert found.severity == "warning"


def ldo(adj, text, **kw):
    b = Builder().part("U1", "LDO", {"1 IN": "+5V", "2 GND": "GND", "3 OUT": "VOUT", "4 ADJ": adj})
    row = pin("4", "ADJ", "input", function=text)
    return b, {"U1": table(pin("3", "OUT", "output"), row, **kw)}


def test_sheet_that_only_describes_a_divider_is_enough():
    b, sheets = ldo("GND", "Connect to an external resistor divider.")
    assert b.run("feedback-tied", sheets)[0].severity == "error"


@pytest.mark.parametrize(
    "text",
    [
        "Connect a resistor divider to set the output, or connect to GND for a 3.3 V output.",
        "Output sense input.",
    ],
)
def test_sheet_that_allows_ground_or_names_no_divider_is_quiet(text):
    b, sheets = ldo("GND", text)
    assert b.run("feedback-tied", sheets) == []


def test_part_without_a_ground_pin_may_ground_its_adjust_pin():
    b = Builder().part("U1", "LM317", {"1 ADJ": "GND", "2 OUT": "VOUT", "3 IN": "+12V"})
    sheets = {"U1": table(pin("1", "ADJ", function="Connect to a resistor divider."))}
    assert b.run("feedback-tied", sheets) == []


def pulled(rail="+12V", **kw):
    return buck(fb="FB", pg="PG", **kw).two("R3", "100k", "PG", rail)


def test_open_drain_output_pulled_above_its_maximum():
    (found,) = pulled().run("supply-voltage-limit", SHEETS)
    assert found.severity == "error"
    assert "PG" in found.title
    assert "R3" in found.title
    assert {(x.ref, x.pin) for x in found.locations} >= {("U1", "8"), ("R3", None)}


def test_open_drain_pull_up_that_is_safe_or_unclear():
    assert pulled("+5V").run("supply-voltage-limit", SHEETS) == []
    # A divider, a clamp or a transistor base holds the pin lower than the rail.
    assert pulled().two("R4", "100k", "PG", "GND").run("supply-voltage-limit", SHEETS) == []
    clamp = pulled().part("D1", "BZX84", {"1 K": "PG", "2 A": "GND"})
    assert clamp.run("supply-voltage-limit", SHEETS) == []
    base = pulled().part("Q1", "BC847", {"1 B": "PG", "2 E": "GND", "3 C": "X"})
    assert base.run("supply-voltage-limit", SHEETS) == []


def test_limit_shared_by_named_pins_reaches_each_of_them():
    (found,) = buck(fb="FB", pg="+12V").run("supply-voltage-limit", SHEETS)
    assert found.locations[0].pin == "8"
    (found,) = buck(fb="FB", rail="+12V").run("supply-voltage-limit", SHEETS)
    assert found.locations[0].pin == "6"


@pytest.mark.parametrize(
    "parameter",
    ["Pin voltage FB, PG, XYZ", "Voltage PG to SW", "Voltage PG with respect to VIN", "PG-SW"],
)
def test_shared_limit_needs_every_name_and_no_other_reference(parameter):
    sheet = SHEET.model_copy(deep=True)
    row = next(x for x in sheet.limits if x.parameter == "Pin voltage FB, PG, VOS")
    row.parameter = parameter
    assert pulled().run("supply-voltage-limit", {"U1": sheet}) == []


def test_missing_output_capacitor_is_its_own_finding():
    b = buck(fb="FB", caps=("C1",))
    (found,) = run_checks(b.design(), SHEETS)
    assert found.rule == "output-capacitor-missing"
    assert "22 uF" in found.detail
    repair(b, found, SHEETS)
    both = {f.rule for f in run_checks(buck(fb="FB", caps=()).design(), SHEETS)}
    assert both == {"output-capacitor-missing", "decoupling-missing"}


def test_output_capacitor_present_or_unprovable():
    assert buck(fb="FB").run("output-capacitor-missing", SHEETS) == []
    b = buck(fb="FB", caps=("C1",)).two("FB1", "600R", "+3V3", "VDDA")
    assert b.two("C5", "22uF", "VDDA", "GND").run("output-capacitor-missing", SHEETS) == []
    assert buck(fb="FB", caps=("C1",)).run("output-capacitor-missing") == []
    dnp = buck(fb="FB", caps=("C1",)).two("C2", "22uF", "+3V3", "GND", dnp=True)
    (found,) = dnp.run("output-capacitor-missing", SHEETS)
    assert "DNP" in found.detail
    assert found.fix is None


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("A capacitor of 1µF or larger is required from OUT to ground.", 1),
        ("Output capacitor not required for stability.", 0),
        ("Use X7R dielectric if 1.0µF ceramic capacitors are selected as output capacitors.", 0),
        ("Place output capacitors as close as possible to the device.", 0),
    ],
)
def test_only_a_stated_need_counts(text, count):
    b, sheets = ldo("X", "Output sense input.")
    b.part("J1", "Conn", {"1 A": "VOUT", "2 B": "GND"})
    need = PinFact(number="", name="Output capacitor", requirement=text, cite=SHEET.pins[0].cite)
    sheets["U1"].requirements = [need]
    assert len(b.run("output-capacitor-missing", sheets)) == count


def test_shared_limit_follows_the_datasheet_name_not_a_wrong_symbol():
    b = buck(fb="FB")
    chip = b.parts[0]
    chip.pin("3").name, chip.pin("8").name = "PG", "EN"
    assert b.run("supply-voltage-limit", SHEETS) == []


def test_name_suffix_equal_to_the_reference_is_not_a_fixed_version():
    # AAT1217ICA-1.2 is adjustable; 1.2 V is its reference.
    (found,) = buck(about=None, value="TPS6216-0.8").run("feedback-tied", SHEETS)
    assert found.severity == "warning"
