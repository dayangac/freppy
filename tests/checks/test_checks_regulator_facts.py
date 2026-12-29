import json
from pathlib import Path

import pytest
from checks_helpers import Builder, facts, limit, pin, repair, table

from freppy.checks import run_checks
from freppy.models import PartFacts

# Extracted from the TI datasheet.
SHEET = json.loads((Path(__file__).parent / "fixtures" / "tps62160.json").read_text())
SHEETS = {"U1": PartFacts.model_validate(SHEET)}


def buck(top, bottom, rail="+3V3", vin="+12V"):
    b = Builder().part(
        "U1",
        "TPS62160DSG",
        {
            "1 PGND": "GND",
            "2 VIN": vin,
            "3 EN": vin,
            "4 AGND": "GND",
            "5 FB": "FB",
            "6 VOS": rail,
            "7 SW": "SW",
            "8 PG": None,
            "9 PAD": "GND",
        },
    )
    b.two("L1", "2.2uH", "SW", rail).two("C1", "10uF", vin, "GND").two("C2", "22uF", rail, "GND")
    return b.two("R1", top, rail, "FB").two("R2", bottom, "FB", "GND")


@pytest.mark.parametrize(
    ("top", "bottom", "rail"), [("1.21M", "383k", "+3V3"), ("1.2M", "390k", "+3V3")]
)
def test_right_divider_is_clean(top, bottom, rail):
    b = buck(top, bottom, rail)
    assert [f.title for f in b.run("feedback-divider", SHEETS)] == []


@pytest.mark.parametrize(("top", "bottom"), [("383k", "1.21M"), ("1.21M", "383k")])
def test_wrong_divider_is_found_and_fixed(top, bottom):
    b = buck(top, bottom, "+3V3" if top == "383k" else "+5V")
    (found,) = b.run("feedback-divider", SHEETS)
    assert found.severity == "error"
    assert len(found.evidence) == 2
    repair(b, found, SHEETS)


def test_input_above_the_absolute_maximum():
    (found,) = buck("1.21M", "383k", vin="+24V").run("supply-voltage-limit", SHEETS)
    assert "absolute maximum" in found.title


def test_correct_board_has_no_findings():
    b = buck("1.21M", "383k")
    assert [f.title for f in run_checks(b.design(), SHEETS)] == []


def test_swapped_divider_resistors_are_swapped_back():
    b = buck("383k", "1.21M")
    (found,) = b.run("feedback-divider", SHEETS)
    # The sheet limits R2 to 400k, so scaling R1 up to match 1.21M would be wrong.
    assert {(e.ref, e.value) for e in found.fix.edits} == {("R1", "1.21M"), ("R2", "383k")}


def test_no_fix_when_it_would_need_an_extreme_resistor():
    (found,) = buck("383k", "1M").run("feedback-divider", SHEETS)
    assert found.fix is None


@pytest.mark.parametrize("number", ["1", "2", "4", "9"])
def test_open_supply_ground_or_thermal_pad(number):
    b = buck("1.21M", "383k")
    next(p for p in b.parts if p.ref == "U1").pin(number).net = None
    (found,) = b.run("required-level-floating", SHEETS)
    assert found.locations[0].pin == number


def test_open_signal_input_with_a_supply_like_name():
    b = Builder().part("U1", "CMP", {"1 VIN1": None, "2 GND": "GND"})
    sheet = table(pin("1", "VIN1", "input", function="Comparator input"))
    assert b.run("required-level-floating", {"U1": sheet}) == []


def test_minimum_supply_current_from_a_real_sheet():
    # Wording from the ESP32-S3-WROOM-1 sheet.
    need = limit(
        "Current delivered by external power supply", "recommended", unit="A", pin="1", min=0.5
    )
    b = Builder().part("U1", "ESP32", {"1 3V3": "+3V3", "2 GND": "GND"}).track("+3V3", 0.02)
    (found,) = b.run("track-too-thin", {"U1": facts(limits=[need])})
    assert "needs a supply of at least 0.5 A" in found.detail
    b.tracks[0].width = 0.2
    assert b.run("track-too-thin", {"U1": facts(limits=[need])}) == []


def test_one_of_two_ground_pins_open_is_only_a_warning():
    sheet = {"U1": table(*(pin(n, "GND", function="Ground") for n in "12"))}
    (found,) = (
        Builder()
        .part("U1", "A", {"1 GND": "GND", "2 GND": None})
        .two("C1", "1u", "+5V", "GND")
        .run("required-level-floating", sheet)
    )
    assert found.severity == "warning"
    both = Builder().part("U1", "A", {"1 GND": None, "2 GND": None})
    assert [f.severity for f in both.run("required-level-floating", sheet)] == ["error", "error"]
