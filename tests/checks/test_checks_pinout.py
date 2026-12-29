import pytest
from checks_helpers import Builder, facts, pin, table

from freppy.checks import absorbed
from freppy.checks.rules.pinout import _agree, _forms
from freppy.models import Finding, Location


def compare(symbol, sheet, footprint=None, package=None, alternates=None):
    pins = {f"{n} {name}": f"N{n}" for n, name in symbol.items()}
    b = Builder().part("U1", "X", pins, footprint=footprint)
    found = table(
        *(pin(n, name, None, *(alternates or {}).get(n, [])) for n, name in sheet.items()),
        package=package,
    )
    return b.run("pinout-mismatch", {"U1": found})


LDO = {"1": "VIN", "2": "GND", "3": "EN", "4": "NC", "5": "VOUT"}


def test_two_pins_swapped():
    (found,) = compare(LDO, LDO | {"1": "EN", "3": "VIN"}, "SOT-23-5", "SOT-23-5")
    assert found.title == "U1 pins 1 and 3 are swapped against the datasheet"
    assert {x.pin for x in found.locations} == {"1", "3"}
    assert "pin 1: symbol VIN, datasheet EN" in found.detail
    assert found.confidence == 0.9
    assert sum(c.source == "part.pdf" for c in found.evidence) == 2


def test_whole_table_differs():
    other = {"1": "GND", "2": "VOUT", "3": "VIN", "4": "NC", "5": "EN"}
    (found,) = compare(LDO, other)
    assert "another package or part" in found.title
    assert found.confidence < 0.7
    assert len(found.locations) == 4


def test_one_opposed_pin_is_a_warning():
    (found,) = compare(LDO, LDO | {"4": "GND"} | {"3": "GND"})
    assert found.severity == "warning"


@pytest.mark.parametrize(("a", "b"), [("PA1", "PA10"), ("OUT1", "OUT2"), ("IN1", "IN2")])
def test_numbered_names_are_different_pins(a, b):
    (found,) = compare({"1": a, "2": b, "3": "GND"}, {"1": b, "2": a, "3": "GND"})
    assert "swapped" in found.title


@pytest.mark.parametrize(
    ("symbol", "sheet"),
    [
        ("VCC", "VDD"), ("PA0", "PA0/ADC0"), ("PA0-WKUP", "PA0"), ("~{RESET}", "NRST"),
        ("~{CS}", "CSB"), ("EP", "GND"), ("PAD", "Exposed_Pad"), ("VIN", "IN"), ("OUT", "VOUT"),
        ("SDA/SDI", "SDI"), ("NC", "VDD"), ("~", "VDD"), ("Pin_1", "VDD"), ("SHDN_N", "EN"),
        ("VDD_1", "VDD"), ("ADJ", "FB"), ("DI(IO0)", "IO0"), ("WKUP", "WAKE"),
    ],
)  # fmt: skip
def test_naming_variants(symbol, sheet):
    rest = {"2": "GND", "3": "XYZ"}
    assert compare({"1": symbol} | rest, {"1": sheet} | rest) == []


def test_alternate_function_name_agrees():
    symbol = {"1": "SWDIO", "2": "SWCLK", "3": "GND"}
    sheet = {"1": "PA13", "2": "PA14", "3": "GND"}
    assert compare(symbol, sheet, alternates={"1": ["SWDIO"], "2": ["SWCLK"]}) == []


def test_other_package_and_uncited_table_are_skipped():
    swapped = LDO | {"1": "EN", "3": "VIN"}
    assert compare(LDO, swapped, "Package_TO_SOT_SMD:SOT-23-5", "SOT-89") == []
    assert compare(LDO, swapped, "Package_TO_SOT_SMD:SOT-23-5", "SOT-23-6") == []
    assert len(compare(LDO, swapped, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "8-SOIC (D)")) == 1
    uncited = facts({"1": "EN", "3": "VIN"})
    for p in uncited.pins:
        p.cite = None
    b = Builder().part("U1", "X", {f"{n} {v}": "N" for n, v in LDO.items()})
    assert b.run("pinout-mismatch", {"U1": uncited}) == []


def native(pin_number, ref="M1", id="n1"):
    title = f"No pad found for pin {pin_number} (BAT) in schematic."
    return Finding(
        id=id, rule="parity_net_conflict", severity="warning", title=title, detail=title,
        locations=[Location(ref=ref)], origin="native",
    )  # fmt: skip


def test_native_missing_pads_are_absorbed():
    b = Builder().part("M1", "X", {"15 A": "GND", "16 B": "BAT", "1 C": "GND"})
    b.two("C1", "1uF", "BAT", "GND").pad("M1", "1", 0)
    ours = b.run("pin-pad-mismatch")
    both = [native("15"), native("16", id="n2"), native("17", id="n3"), native("15", "M2", "n4")]
    assert absorbed(both, ours) == {"n1": ours[0].id, "n2": ours[0].id}


def test_extra_pad_findings_absorb_nothing():
    b = Builder().part("U1", "X", {"1 A": "GND"}).pad("U1", "1", 0).pad("U1", "2", 1)
    assert absorbed([native("2", "U1")], b.run("pin-pad-mismatch")) == {}


@pytest.mark.parametrize(
    ("symbol", "printed", "alternates"),
    [
        ("VSS", "VSS/VSSA", ()),
        ("VSSA", "VSS/VSSA", ()),
        ("PA0", "PA0/WKUP (PA0)", ()),
        ("PF0", "PF0-OSC_IN (PF0)", ()),
        ("OSC_IN", "PF0-OSC_IN (PF0)", ()),
        ("PA13", "PA13 (JTMS-SWDIO)", ()),
        ("SWDIO", "PA13 (JTMS-SWDIO)", ()),
        ("BOOT0", "PB8-BOOT0", ()),
        ("CRS_SYNC", "PA8", ("CRS_ SYNC",)),
    ],
)
def test_printed_name_forms_agree(symbol, printed, alternates):
    sheet = _forms(printed).union(*map(_forms, alternates))
    assert _agree(_forms(symbol), sheet)


def test_a_stray_space_does_not_make_a_shared_word():
    b = Builder().part("U1", "MCU", {"1 SYNC": "A", "2 PB6": "B"})
    rows = [pin("1", "PB6", None, "CRS_ SYNC"), pin("2", "SYNC")]
    assert len(b.run("pinout-mismatch", {"U1": table(*rows)})) == 1


def test_partly_verified_table_gives_at_most_a_warning():
    b = Builder().part("U1", "MCU", {"1 PB6": "A", "2 PB7": "B", "3 PB8": "C"})
    rows = [pin("1", "PB7"), pin("2", "PB6"), pin("3", "PB8")]
    (whole,) = b.run("pinout-mismatch", {"U1": table(*rows)})
    assert whole.severity == "error"
    partly = table(*rows).model_copy(update={"partly_verified": True})
    (found,) = b.run("pinout-mismatch", {"U1": partly})
    assert found.severity == "warning"
    assert "partly verified" in found.detail
