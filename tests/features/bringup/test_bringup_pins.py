import re
import shutil
import subprocess
import sys

import pytest
from bringup_board import chip, design, facts, part, strap, two, usual

from freppy.features.bringup import headers
from freppy.features.bringup.pins import clean, code_of
from freppy.features.bringup.sheet import make_sheet

CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
CXX = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")


def chips(board, known=None):
    return make_sheet(board, known or {}).controllers


def rows(board, known=None):
    return {r.name: r for r in chips(board, known)[0].rows}


def nasty():
    """Net names that are no names in any language, and that clash."""
    return chip(
        PA0="/~{CS}", PA1="CS_N", PA2="/a/3V3 sense", PA3="/b/3v3-SENSE", PA4='x*/ #error "\\', PA5="int",
        PA6="ü", PA7="USB_D+", PB0="USB_D-", PB1="_", PB2="??/", PB3="A//B",
    )  # fmt: skip


def esp():
    pins = {
        str(i): (f"IO{i}", n, "bidirectional")
        for i, n in {4: "LED", 5: "/~{CS}", 6: "class", 0: "BOOT"}.items()
    }
    pins |= {
        "40": ("3V3", "+3V3", "power_in"),
        "41": ("GND", "GND", "power_in"),
        "39": ("GPIO39", "SENSE", "input"),
    }
    return part("U1", "ESP32-S3-WROOM-1", pins, "RF_Module:ESP32-S3-WROOM-1")


def test_directions_are_only_given_when_something_shows_them():
    found = rows(usual())
    assert (found["PA5"].direction, found["PA5"].direction_from) == ("output", "D1 is an LED")
    assert found["PA0"].direction == "input"
    assert found["PB6"].direction == "both"
    assert found["PA2"].direction == "output"
    assert found["PC0"].direction == "unknown"
    assert "J2 pin 4" in found["PB6"].on


def test_a_pin_is_marked_only_when_the_datasheet_says_so():
    said = [strap("0", "GPIO0", "Strapping pin: selects the boot mode at reset"),
            strap("6", "GPIO6", "Connected to the integrated SPI flash"),
            strap("4", "GPIO4", "General purpose, ADC channel")]  # fmt: skip
    found = rows(design(esp()), facts(pins=said))
    assert found["IO0"].reserved == "sets the boot mode at reset"
    assert found["IO0"].cite.page == 9
    assert found["IO6"].reserved == "belongs to the flash memory"
    assert found["IO4"].reserved == ""
    assert (found["GPIO39"].reserved, found["GPIO39"].reserved_from) == ("input only", "symbol")
    unread = chips(design(esp()))[0]
    assert "not marked" in unread.marks
    assert {r.reserved for r in unread.rows if r.name == "IO0"} == {""}


@pytest.mark.parametrize(
    ("value", "lib"),
    [
        ("CP2102N", "Interface_USB:CP2102N"),
        ("MCP23017", "Interface_Expansion:MCP23017"),
        ("74HC595", "74xx:74HC595"),
    ],
)
def test_other_chips_with_numbered_pins_are_no_controllers(value, lib):
    pins = {str(i): (f"GPIO{i}", f"N{i}", "bidirectional") for i in range(12)}
    assert chips(design(part("U1", value, pins, lib))) == []


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("PA05", "PA5"),
        ("PB3/SWO", "PB3"),
        ("GPIO12/ADC", "GPIO12"),
        ("P0.4", "P0.04"),
        ("D10", "D10"),
        ("VDDA", None),
        ("PAD", None),
    ],
)
def test_pin_codes(name, code):
    assert code_of(name) == code


def test_names_are_valid_and_unique():
    labels = [r.label for r in chips(design(nasty()))[0].rows if r.label]
    assert len(labels) == len(set(labels)) == 12
    assert all(re.fullmatch(r"[A-Z][A-Z0-9_]*", x) for x in labels)
    assert {"CS_N", "CS_N_2", "N3V3_SENSE", "N3V3_SENSE_2", "USB_D_P", "USB_D_N"} <= set(labels)
    assert clean("~{RESET}") == "RESET_N"


@pytest.mark.skipif(CC is None, reason="no C compiler")
@pytest.mark.parametrize(
    "board",
    [design(nasty()), usual(), design(esp()), design(chip("U1", PA0="A"), chip("U2", PA0="A"))],
)
def test_the_c_header_compiles_and_holds_the_right_values(tmp_path, board):
    found = chips(board)
    (tmp_path / "board_pins.h").write_text(headers.make("c", found, 'x */ #error "'))
    checks = []
    text = (tmp_path / "board_pins.h").read_text()
    for name, value in re.findall(r"#define (BOARD_\w+_(?:BIT|GPIO|PORT)) (\S+)", text):
        checks.append(f'_Static_assert({name} == {value}, "{name}");')
    code = (
        '#include "board_pins.h"\n#include "board_pins.h"\n'
        + "\n".join(checks)
        + "\nint main(void){return 0;}\n"
    )
    (tmp_path / "t.c").write_text(code)
    done = subprocess.run(
        [CC, "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-o", "t", "t.c"], check=False, cwd=tmp_path, capture_output=True, text=True
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert len(checks) >= 2


@pytest.mark.skipif(CXX is None, reason="no C++ compiler")
@pytest.mark.parametrize("board", [design(nasty()), design(esp())])
def test_the_arduino_header_compiles_against_a_stand_in(tmp_path, board):
    """The stand-in defines what the cores define, so that a clash of names shows."""
    ports = "\n".join(
        f"#define P{p}{n} {16 * i + n}" for i, p in enumerate("ABC") for n in range(16)
    )
    (tmp_path / "Arduino.h").write_text(
        f"#include <stdint.h>\n{ports}\n#define LED_BUILTIN 13\n"
        "static const uint8_t SS=1, MOSI=2, MISO=3, SCK=4, SDA=5, SCL=6, A0=7, D0=8, TX=9, RX=10;\n"
    )
    (tmp_path / "pins.h").write_text(headers.make("arduino", chips(board), "demo"))
    (tmp_path / "t.cpp").write_text('#include "pins.h"\nint main(){return 0;}\n')
    done = subprocess.run(
        [CXX, "-std=c++11", "-I.", "-fsyntax-only", "t.cpp"],
        check=False,
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


def test_atmega_numbers_are_those_of_the_standard_variant():
    # digital_pin_to_port_PGM and digital_pin_to_bit_mask_PGM, written out by hand.
    want = {
        "PD0": "0",
        "PD3": "3",
        "PD7": "7",
        "PB0": "8",
        "PB1": "9",
        "PB5": "13",
        "PC0": "A0",
        "PC5": "A5",
        "PB6": None,
        "PC6": None,
    }
    assert {k: headers.arduino_pin("avr328", k) for k in want} == want


def test_the_micropython_constants_run(tmp_path):
    for board, expected in (
        (design(esp()), {"LED": 4, "CS_N": 5, "CLASS": 6, "BOOT": 0}),
        (usual(), {"LED": "A5", "SCL": "B6"}),
    ):
        file = tmp_path / "board_pins.py"
        file.write_text(headers.make("micropython", chips(board), "demo\nimport os"))
        run = subprocess.run(
            [sys.executable, "-I", "-c", "import runpy,sys,json;print(json.dumps({k:v for k,v in runpy.run_path(sys.argv[1]).items() if k[0]!='_'}))", str(file)],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        found = __import__("json").loads(run.stdout)
        assert expected.items() <= found.items()
        assert "os" not in found


def test_formats_that_are_not_known_are_refused():
    avr = part(
        "U1",
        "ATmega328P-AU",
        {str(i): (f"PB{i}", f"N{i}", "bidirectional") for i in range(6)},
        "MCU_Microchip_ATmega:ATmega328P-A",
    )
    with pytest.raises(headers.NoHeader, match="MicroPython"):
        headers.make("micropython", chips(design(avr)), "demo")
    with pytest.raises(headers.NoHeader, match="no controller"):
        headers.make("c", chips(design(two("R1", "1k", "A", "B"))), "demo")


def test_the_table_cannot_start_a_formula():
    board = design(chip(PA0="=HYPERLINK(1)", PA1="@x"))
    lines = headers.make("csv", chips(board), "demo").splitlines()
    assert not any(cell.startswith(("=", "@")) for line in lines for cell in line.split(","))
