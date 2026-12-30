import json
import re
from pathlib import Path

import pytest
from firmware_code import write

from freppy.features.firmware.files import ReadError
from freppy.features.firmware.read import read

HERE = Path(__file__).parent
CODE = HERE / "code"
# What the same programs did when they were run against headers and modules that only write down each call.
TRUTH = json.loads((HERE / "truth.json").read_text())


def pins(found, uno=False):
    out = {}
    for p in found.pins:
        raw = re.sub(r"^GPIO_NUM_", "", p.raw)
        if uno and p.numbering == "port":
            raw = re.sub(r"^P[A-D]", "", raw)
        out[raw] = f"{raw} {p.direction} {p.role or '-'}"
    return out


def sketch(tmp_path, text, name="app/app.ino"):
    return read(tmp_path, write(tmp_path, {name: text}))


@pytest.mark.parametrize("name", sorted(TRUTH))
def test_reads_what_the_running_program_does(name):
    found = read(CODE, name)
    assert sorted(pins(found, name.startswith("uno")).values()) == sorted(TRUTH[name])


def test_at_least_nine_of_ten_pins_are_read():
    right = total = 0
    for name, want in TRUTH.items():
        got = set(pins(read(CODE, name), name.startswith("uno")).values())
        right, total = right + len(got & set(want)), total + len(want)
    assert total >= 140
    assert right / total >= 0.9


def test_names_and_lines():
    found = {p.name: p for p in read(CODE, "uno_robot").pins if p.name}
    assert (found["TRIG"].raw, found["TRIG"].file, found["TRIG"].line) == ("7", "uno_robot.ino", 5)


def test_what_two_boards_change_is_not_read():
    found = read(CODE, "s3_boards")
    assert found.pins
    found = read(CODE, "un_envs")
    assert [p.name for p in found.pins] == ["FAN"]
    assert [x.text for x in found.not_read] == ["LED"]


def test_a_missing_file_is_named():
    found = read(CODE, "un_missing")
    assert found.not_read
    assert any("not found" in x.why for x in found.not_read)


def test_several_programs_are_not_mixed():
    found = read(CODE, "un_two")
    assert not found.pins
    assert found.programs == ["receiver", "sender"]
    assert read(CODE, "un_two/sender").pins


def test_ioc_and_overlay():
    found = {p.raw: p for p in read(CODE, "cube_ioc").pins}
    assert (found["PA2"].role, found["PA5"].name, found["PB6"].role) == ("TX", "LED", "SCL")
    found = {p.raw: p for p in read(CODE, "zephyr_nrf").pins}
    assert (found["P0.13"].name, found["P1.09"].name, found["P0.26"].role) == ("led0", "red_led", "SDA")


def test_a_pin_twice_in_an_ioc_is_not_read(tmp_path):
    write(tmp_path, {"app/a.ioc": "PA5.Signal=GPIO_Output\nPA5.Signal=GPIO_Input\n"})
    assert read(tmp_path, "app").not_read


@pytest.mark.parametrize(
    "line",
    [
        "pinMode(random(5), OUTPUT);", "int p = 3; if (x()) p = 4; pinMode(p, OUTPUT);", "pinMode(UNKNOWN_PIN, OUTPUT);",
        "pinMode(EEPROM.read(0), OUTPUT);", "for (int i = 0; i < n(); i++) pinMode(i, OUTPUT);", "DDRB = 0x3F & mask();",
    ],
)  # fmt: skip
def test_a_computed_pin_is_never_guessed(tmp_path, line):
    found = sketch(tmp_path, f"void setup() {{ {line} }}\nvoid loop() {{}}\n")
    assert not found.pins
    assert found.not_read


def test_pins_from_a_constructor_are_no_default_pins(tmp_path):
    found = sketch(tmp_path, "HardwareSerial Serial3(PB11, PB10);\nvoid setup() { Serial3.begin(9600); }\nvoid loop() {}\n")
    assert {p.raw for p in found.pins} == {"PB11", "PB10"}


def test_a_class_is_no_call(tmp_path):
    found = sketch(tmp_path, "class Motor { public: Motor(int a) : a_(a) { pinMode(a_, OUTPUT); } private: int a_; };\nMotor m(7);\nvoid setup() {}\nvoid loop() {}\n")
    assert [p.raw for p in found.pins] == ["7"]
    assert not found.not_read


def test_shift_helpers_make_no_pin(tmp_path):
    found = sketch(tmp_path, "void setup() { DDRB |= _BV(PB1); helper(_BV(PB0)); }\nvoid loop() {}\n")
    assert [p.raw for p in found.pins] == ["PB1"]


def test_a_list_in_a_loop(tmp_path):
    found = sketch(tmp_path, "void setup() { for (auto p : {4, 5}) pinMode(p, OUTPUT); }\nvoid loop() {}\n")
    assert [p.raw for p in found.pins] == ["4", "5"]


def test_a_member_of_a_dictionary_keeps_its_line(tmp_path):
    write(tmp_path, {"app/code.py": "import board, digitalio\nPINS = {\n  'red': board.GP13,\n}\nx = digitalio.DigitalInOut(PINS['red'])\n"})
    p = read(tmp_path, "app").pins[0]
    assert (p.file, p.line) == ("code.py", 3)


def test_variables_that_depend_on_each_other_end(tmp_path):
    names = [f"v{i}" for i in range(40)]
    body = "".join(f"  {a} = {b} + {c}; {a} = {c} - {b};\n" for a in names for b, c in zip(names[::7], names[3::7], strict=False))
    text = f"int {', '.join(names)};\nvoid setup() {{ pinMode(v1, OUTPUT); }}\nvoid loop() {{\n{body}}}\n"
    assert sketch(tmp_path, text).not_read


@pytest.mark.parametrize("path", ["../out", "/etc", ".freppy/x", "app/link", "app/none"])
def test_stays_inside_the_workspace(tmp_path, path):
    root = tmp_path / "root"
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "a.ino").write_text("void setup() { pinMode(3, OUTPUT); }")
    (root / ".freppy" / "x").mkdir(parents=True)
    (root / ".freppy" / "x" / "a.ino").write_text("")
    (root / "app").mkdir()
    (root / "app" / "link").symlink_to(tmp_path / "out")
    with pytest.raises(ReadError):
        read(root, path)


def test_runs_nothing(tmp_path):
    mark = tmp_path / "ran"
    write(tmp_path, {"app/main.py": f"from machine import Pin\nopen({str(mark)!r}, 'w').write('x')\n__import__('os').system('touch {mark}')\nPin(5, Pin.OUT)\n"})
    assert [p.raw for p in read(tmp_path, "app").pins] == ["5"]
    assert not mark.exists()


@pytest.mark.parametrize("text", ["#define A A\n" * 3, "((((" * 5000, "#if " + "(" * 3000, "\x00\xff" * 50, "a" * 100_000, "#include \"a.ino\"\n"])
def test_odd_files_do_not_break_it(tmp_path, text):
    try:
        found = sketch(tmp_path, text)
    except ReadError:
        return
    assert not found.pins
