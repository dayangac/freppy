from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from freppy.parts import load_part, to_field
from freppy.parts.convert_legacy import _agree, main, split_label
from freppy.parts.legacy import table

SOURCE = Path(__file__).parents[2] / "legacy" / "pcb.py"
EMPTY: set[str] = set()


def test_every_legacy_part_is_there_and_has_copper():
    names = {
        n.name for n in ast.parse(SOURCE.read_text()).body
        if isinstance(n, ast.ClassDef) and [getattr(b, "id", "") for b in n.bases] == ["part"]
    }
    assert set(table()) == names
    assert len(names) == 166
    for name in names:
        part = load_part(f"legacy:{name}")
        assert part.pads and part.courtyard, name
        assert to_field(part).leaves, name


def test_committed_data_matches_the_script(tmp_path):
    main(SOURCE, tmp_path / "again.json")
    assert json.loads((tmp_path / "again.json").read_text()) == table()


def test_hall_sensor_contradiction_is_kept_as_a_warning():
    part = load_part("legacy:Hall_SOT23")
    assert part.pin_names == {"1": "Vcc", "2": "out", "3": "gnd"}
    text = " ".join(part.warnings)
    assert "pad 1: source comment says 'output', label says 'Vcc'" in text
    assert "pad 2: source comment says 'input', label says 'out'" in text


def test_other_contradictions():
    assert any("PB3" in w and "'PB2'" in w for w in load_part("legacy:ATmega644_TQFP").warnings)
    lcd = load_part("legacy:header_LCD").warnings
    assert any("pad 1 is labelled as pin 14" in w for w in lcd)


def test_units_and_direction():
    part = load_part("Hall_SOT23")
    one = next(p for p in part.pads if p.number == "1")
    # Inches with y up become millimetres with y down.
    assert (one.x, one.y) == (-1.143, -0.9525)
    assert (one.width, one.height) == pytest.approx((1.016, 0.6096))


def test_holes():
    header = load_part("legacy:header_I2C_hole")
    assert [p.drill for p in header.pads] == [pytest.approx(0.9144)] * 4
    assert all("*.Cu" in p.layers for p in header.pads)
    screw = load_part("legacy:screw_terminal_2")
    assert [p.drill for p in screw.pads] == [pytest.approx(1.27)] * 2
    assert any("drawn as copper" in w for w in screw.warnings)
    switch = load_part("legacy:slide_switch")
    assert sum(not p.plated for p in switch.pads) == 2


def test_runtime_never_touches_the_old_library():
    folder = Path(__file__).parents[2] / "src/freppy/parts"
    for path in folder.glob("*.py"):
        if path.name != "convert_legacy.py":
            assert not re.search(r"convert_legacy|legacy[/.]pcb|\bexec\(|\beval\(", path.read_text())


@pytest.mark.parametrize(
    ("text", "want"),
    [("1 SDI", (1, "SDI")), ("G 1", (1, "G")), ("GND.", (1, "GND")), ("1VCC", (1, "VCC")),
     ("3V3", (None, "3V3")), ("7", (7, "")), ("DB7\n14", (14, "DB7"))],
)  # fmt: skip
def test_split_label(text, want):
    assert split_label(text) == want


@pytest.mark.parametrize(
    ("comment", "label", "same"),
    [("ground", "gnd", True), ("nRESET", "RST", True), ("Clock", "CLK", True),
     ("PA05", "A05", True), ("output", "Vcc", False), ("input", "out", False),
     ("PB3/AIN1/PCINT11", "PB2", False), ("G4 (right N gate)", "GRP", False)],
)  # fmt: skip
def test_agree(comment, label, same):
    assert _agree(comment, label) is same
