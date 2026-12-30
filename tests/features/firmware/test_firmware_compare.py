import json
import random
from collections import Counter
from pathlib import Path

import pytest
from firmware_board import CHIPS, board, chip, design, part, symbol, two
from firmware_code import FAMILIES, write
from firmware_fuzz import draw, rows
from firmware_wrong import pins_of, wrong

from freppy.checks.circuit import Circuit
from freppy.features.bringup.headers import make
from freppy.features.bringup.pins import controllers as bringup_controllers
from freppy.features.firmware.chip import Mapper, line_of, table_named
from freppy.features.firmware.compare import controllers
from freppy.features.firmware.files import ReadError
from freppy.features.firmware.model import Ask
from freppy.features.firmware.read import read
from freppy.features.firmware.service import compare


def held(root, files, d, **ask):
    return compare(root, d, {}, Ask(path=write(root, files), **ask))


def ino(text):
    return {"app/app.ino": text}


def simple(root, line, d, setup="", **ask):
    return held(root, ino(f"{line}\nvoid setup() {{ {setup} }}\nvoid loop() {{}}\n"), d, **ask)


def bad(result):
    return " ".join(r.text for r in result.reasons if r.state == "bad")


@pytest.mark.parametrize("name", sorted(FAMILIES))
def test_a_program_that_fits(tmp_path, name):
    on, code, _, more = FAMILIES[name]
    result = held(tmp_path, code(pins_of(name), **more), board(on))
    assert result.state == "yes", [r.text for r in result.reasons if r.state != "good"]
    assert result.table


@pytest.mark.parametrize("name", sorted(FAMILIES))
def test_no_wrong_program_gets_no_fault_found(tmp_path, name):
    _, code, _, more = FAMILIES[name]
    missed, states = [], Counter()
    for what, pins, d in wrong(name):
        result = held(tmp_path, code(pins, **more), d)
        states[result.state] += 1
        if result.state == "yes":
            missed.append(what)
    assert not missed
    assert states["no"] > 0.8 * states.total()


def test_the_pairs_of_the_random_boards_stand_in_the_symbols():
    for _, _, code, said in rows():
        assert {str(code), f"IO{code}", f"GPIO{code}"} & set(said.split("/"))


@pytest.mark.parametrize("plain", [True, False])
def test_random_boards(tmp_path, plain):
    rnd = random.Random(20261230)
    right, false = Counter(), Counter()
    for _ in range(120):
        for made, changed in ((right, False), (false, True)):
            _, files, d, _ = draw(rnd, changed, plain)
            made[held(tmp_path, files, d).state] += 1
    assert not right["no"]
    assert not false["yes"]
    if plain:
        assert right["yes"] > 40


# The three ways to count pins.


def test_a_gpio_number_is_no_package_pin(tmp_path):
    # GPIO26 is package pin 11, and package pin 26 is GPIO4 with the LED.
    result = simple(tmp_path, "#include <Arduino.h>\n#define LED 26", board("esp32"), "pinMode(LED, OUTPUT);")
    assert result.rows[0].code == "GPIO26"
    assert result.rows[0].number == "11"
    assert result.state == "no"


def test_an_arduino_number_is_no_port_bit(tmp_path):
    # PB2 is the number 2 to the core, which is PD2 and package pin 32.
    result = simple(tmp_path, "#define BTN PB2", board("avr"), "pinMode(BTN, INPUT);")
    assert (result.rows[0].code, result.rows[0].number) == ("PD2", "32")
    assert "only the number 2" in result.table


def test_analog_read_counts_channels_on_an_avr(tmp_path):
    result = simple(tmp_path, "#define POT 0", board("avr"), "analogRead(POT);")
    assert (result.rows[0].code, result.state) == ("PC0", "yes")
    result = simple(tmp_path, "#define POT 34", board("esp32"), "analogRead(POT);")
    assert (result.rows[0].code, result.state) == ("GPIO34", "yes")


def test_a_number_without_a_table_gets_no_answer(tmp_path):
    result = simple(tmp_path, "#define LED 13", board("stm32"), "pinMode(LED, OUTPUT);")
    assert result.state == "unknown"
    assert "no table" in result.headline
    assert result.rows[0].number == ""


def xiao():
    names = ["D0", "D1", "D2", "D3", "SDA", "SCL", "TX", "RX", "SCK", "SDI", "SDO", "3V3", "GND", "5V"]
    nets = {"D2": "LED", "D0": "BTN", "3V3": "+3V3", "GND": "GND", "5V": "+5V"}
    pins = {str(i + 1): (n, nets.get(n), "power_in" if n in {"3V3", "GND", "5V"} else "bidirectional") for i, n in enumerate(names)}
    return design(
        part("U1", "XIAO_ESP32C3", pins, "legacy:XIAO_ESP32C3"), two("R1", "1k", "LED", "Net-(D1-A)"),
        part("D1", "LED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"), two("SW1", "SW_Push", "BTN", "GND"),
    )  # fmt: skip


def test_d2_of_a_xiao_is_gpio_4(tmp_path):
    result = simple(tmp_path, "#define LED D2", xiao(), "pinMode(LED, OUTPUT);")
    assert (result.rows[0].number, result.state) == ("3", "yes")
    result = simple(tmp_path, "#define LED 4", xiao(), "pinMode(LED, OUTPUT);")
    assert (result.rows[0].number, result.state) == ("3", "yes")
    # GPIO2 is D0, where the button is.
    result = simple(tmp_path, "#define LED 2", xiao(), "pinMode(LED, OUTPUT);")
    assert (result.rows[0].number, result.state) == ("1", "no")


XIAO_NETS = {"D1": "ws2812b", "D4": "SDA", "D5": "SCL", "D7": "led", "SDA": "SDA", "SCL": "SCL"}


def printed(value, names, nets=None):
    """A module that only knows the names printed on it."""
    nets = nets or XIAO_NETS
    supply = {"3V3": "+3V3", "GND": "GND", "5V": "+5V"}
    pins = {str(i + 1): (n, supply.get(n) or nets.get(n), "power_in" if n in supply else "passive") for i, n in enumerate([*names, *supply])}
    return design(
        part("M1", value, pins), two("R1", "1k", "led", "Net-(D1-A)"),
        part("D1", "LED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"),
        part("D2", "WS2812B", {"1": ("VDD", "+5V", "power_in"), "2": ("DOUT", None, "output"), "3": ("GND", "GND", "power_in"),
                               "4": ("DIN", "ws2812b", "input")}, "LED:WS2812B"),
        part("J1", "Conn_01x04", {"1": ("Pin_1", "GND"), "2": ("Pin_2", "+3V3"), "3": ("Pin_3", "SDA"), "4": ("Pin_4", "SCL")}),
    )  # fmt: skip


D_NAMES = [f"D{n}" for n in range(11)]
GENERIC = "Module_XIAO_Generic_SocketSMD"


def lights(tmp_path, d, led, strip, sda, scl, **ask):
    text = f"#include <Wire.h>\nconst int LED = {led};\nconst int WS2812B_PIN = {strip};"
    return simple(tmp_path, text, d, f"Wire.begin({sda}, {scl}); pinMode(LED, OUTPUT); pinMode(WS2812B_PIN, OUTPUT);", **ask)


@pytest.mark.parametrize(("name", "numbers"), [("s3", (44, 2, 5, 6)), ("c3", (20, 3, 6, 7)), ("c6", (17, 1, 22, 23))])
def test_the_named_board_says_which_gpio_a_printed_name_is(tmp_path, name, numbers):
    d = printed(GENERIC, D_NAMES)
    result = lights(tmp_path, d, *numbers, board=f"seeed_xiao_esp32{name}")
    assert ({r.number for r in result.rows}, result.state) == ({"8", "2", "5", "6"}, "yes"), result.headline
    assert lights(tmp_path, d, "D7", "D1", "D4", "D5", board=f"seeed_xiao_esp32{name}").state == "yes"
    led, strip, sda, scl = numbers
    assert lights(tmp_path, d, led, strip, scl, sda, board=f"seeed_xiao_esp32{name}").state == "no"
    assert lights(tmp_path, d, strip, led, sda, scl, board=f"seeed_xiao_esp32{name}").state != "yes"


def test_a_printed_bus_name_is_a_gpio_too(tmp_path):
    d = printed(GENERIC, ["D0", "D1", "D2", "D3", "SDA", "SCL", "D6", "D7", "D8", "D9", "D10"])
    assert lights(tmp_path, d, 44, 2, 5, 6, board="seeed_xiao_esp32s3").state == "yes"
    assert lights(tmp_path, d, 44, 2, 6, 5, board="seeed_xiao_esp32s3").state == "no"


@pytest.mark.parametrize("numbers", [(44, 2, 5, 6), (20, 3, 6, 7), (45, 46, 47, 48)])
def test_a_generic_module_needs_the_name_of_the_board(tmp_path, numbers):
    result = lights(tmp_path, printed(GENERIC, D_NAMES), *numbers)
    assert result.state == "unknown"
    assert "seeed_xiao_esp32s3" in result.headline


@pytest.mark.parametrize(
    "value",
    ["Pico", "Pico_Socket", "Feather_Socket", "Adafruit_Feather_Generic", "Nano_Socket", "Arduino_Nano_Socket", "Arduino_Nano_33_BLE", "Arduino_Socket",
     "ESP32_DevKit", "ESP32-DevKitC", "DOIT_ESP32_DevKit_V1", "DevKit_Socket", "ESP32-S3-DevKitC-1", "XIAO"],
)  # fmt: skip
@pytest.mark.parametrize("board", [None, "esp32dev", "featheresp32", "rpipico", "esp32-s3-devkitc-1", "seeed_xiao_rp2040", "arduino_nano_esp32"])
def test_a_printed_name_never_proves_that_a_gpio_is_not_there(tmp_path, value, board):
    names = [*(f"D{n}" for n in range(14)), "A0", "A1", "A2", "A3"]
    d = printed(value, names, {"D1": "ws2812b", "D7": "led", "D8": "SDA", "D9": "SCL"})
    for numbers in [(33, 27, 21, 22), (13, 12, 23, 22), (45, 46, 47, 48), ("GPIO_NUM_33", "GPIO_NUM_27", 21, 22)]:
        result = lights(tmp_path, d, *numbers, board=board)
        # The one pair that is settled: a Nano socket, and the Nano that sits in it.
        if (value, board) != ("Arduino_Nano_Socket", "arduino_nano_esp32"):
            assert "has no pin" not in bad(result), result.headline
        assert result.state != "yes", result.headline


def test_a_nano_socket_takes_more_than_one_nano(tmp_path):
    names = [*(f"D{n}" for n in range(14)), *(f"A{n}" for n in range(8))]
    d = printed("Arduino_Nano_Socket", names, {"D3": "ws2812b", "D7": "led", "A4": "SDA", "A5": "SCL"})
    for name in (None, "nano", "arduino_nano_esp32"):
        assert lights(tmp_path, d, "7", "3", "A4", "A5", board=name).state == "yes"
        assert lights(tmp_path, d, "3", "7", "A4", "A5", board=name).state != "yes"
        assert lights(tmp_path, d, "7", "3", "A5", "A4", board=name).state == "no"


@pytest.mark.parametrize("name", ["XIAO_ESP32S3", "XIAO_ESP32C3"])
def test_one_wrong_number_on_a_generic_module(tmp_path, name):
    table = table_named(name).names
    d, right = printed(GENERIC, D_NAMES), [table[x].removeprefix("GPIO") for x in ("D7", "D1", "D4", "D5")]
    for place in range(4):
        for other in {table[x].removeprefix("GPIO") for x in D_NAMES} - {right[place]}:
            numbers = [other if i == place else x for i, x in enumerate(right)]
            assert lights(tmp_path, d, *numbers, board=name).state != "yes", numbers


def test_two_boards_named_for_one_module(tmp_path):
    files = {
        "app/platformio.ini": "[env:x]\nplatform = espressif32\nboard = seeed_xiao_esp32c3\nframework = arduino\n",
        "app/src/main.cpp": "#include <Arduino.h>\n#define LED 44\nvoid setup() { pinMode(LED, OUTPUT); }\nvoid loop() {}\n",
    }
    assert held(tmp_path, files, printed(GENERIC, D_NAMES), board="seeed_xiao_esp32s3").state == "unknown"


def test_an_equal_name_beats_a_word_of_the_same_meaning(tmp_path):
    d = printed(GENERIC, D_NAMES)
    result = lights(tmp_path, d, "D7", "D1", "D4", "D5")
    assert result.state == "yes", result.headline
    assert lights(tmp_path, d, "D1", "D7", "D4", "D5").state != "yes"


def test_sda_beats_the_data_line_of_another_part(tmp_path):
    nets = {"D1": "ws2812b", "D7": "led", "D4": "SDA", "D5": "SCL", "D8": "i2c data", "D9": "i2c clock"}
    d = printed(GENERIC, D_NAMES, nets)
    d.parts.append(part("J2", "Conn_01x02", {"1": ("SDA", "i2c data"), "2": ("SCL", "i2c clock")}))
    d = design(*d.parts)
    assert lights(tmp_path, d, "D7", "D1", "D4", "D5").state == "yes"
    assert lights(tmp_path, d, "D7", "D1", "D8", "D9").state != "yes"


def test_two_words_of_the_same_meaning_stay_open(tmp_path):
    result = simple(tmp_path, "#define LAMP D7", printed(GENERIC, D_NAMES), "pinMode(LAMP, OUTPUT);")
    assert (result.state, "just as well" in result.headline) == ("unknown", True)


def test_a_name_of_a_core_needs_the_board(tmp_path):
    d = board("esp32")
    result = simple(tmp_path, "#include <Wire.h>", d, "Wire.begin();")
    assert result.state == "unknown"
    assert "Name that board" in result.headline
    assert simple(tmp_path, "#include <Wire.h>", d, "Wire.begin();", board="esp32dev").state == "yes"
    with pytest.raises(ReadError, match="no pin table"):
        simple(tmp_path, "#include <Wire.h>", d, "Wire.begin();", board="some-other-board")


def test_code_for_another_chip(tmp_path):
    _, code, _, _ = FAMILIES["s3-arduino"]
    result = held(tmp_path, code(pins_of("esp32-arduino"), board="esp32-s3-devkitc-1"), board("esp32"))
    assert result.state == "no"
    assert "ESP32-S3" in result.headline
    result = held(tmp_path, FAMILIES["stm32-cube"][1](pins_of("stm32-cube"), chip="STM32G030K6Tx"), board("stm32"))
    assert "STM32G030" in result.headline


@pytest.mark.parametrize(
    ("text", "chip_line"),
    [("ESP32-WROOM-32E", "ESP32"), ("ESP32-S3-WROOM-1", "ESP32-S3"), ("esp32c3", "ESP32-C3"), ("STM32G030K6T6", "STM32G030"),
     ("ATmega328P-AU", "ATMEGA328"), ("RP2040", "RP2040"), ("ESP-12F", "ESP8266"), ("LM358", "")],
)  # fmt: skip
def test_chip_line(text, chip_line):
    assert line_of(text) == chip_line


# Faults, each with pin, line and net.


def test_a_fault_names_pin_line_and_net(tmp_path):
    result = simple(tmp_path, "#define LED 2", board("uno"), "pinMode(LED, OUTPUT);")
    fault = next(r for r in result.reasons if r.state == "bad")
    assert (fault.pin, fault.net, fault.file, fault.line) == ("U1 pin 17 (PD2)", "BTN", "app.ino", 1)


def test_driving_against_an_output(tmp_path):
    result = simple(tmp_path, "#define THING 16", board("esp32"), "pinMode(THING, OUTPUT);")
    assert "drives the same net" in bad(result)


def test_driving_an_input_only_pin(tmp_path):
    assert "only be an input" in bad(simple(tmp_path, "#define POT 34", board("esp32"), "pinMode(POT, OUTPUT);"))


def test_two_uses_of_one_pin(tmp_path):
    result = simple(tmp_path, "#define LED 9\n#define BTN 9", board("uno"), "pinMode(LED, OUTPUT); pinMode(BTN, INPUT); digitalRead(BTN);")
    assert "in two ways" in bad(result)


def test_serial_takes_its_pins_on_an_uno(tmp_path):
    lib, value, _ = CHIPS["uno"]
    d = design(chip(lib, value, {"16": "LED"}), two("R1", "1k", "LED", "Net-(D1-A)"), part("D1", "LED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"))
    assert simple(tmp_path, "#define LED 1", d, "pinMode(LED, OUTPUT);").state == "yes"
    assert "Serial uses the same pin" in bad(simple(tmp_path, "#define LED 1", d, "Serial.begin(9600); pinMode(LED, OUTPUT);"))


def test_half_a_bus(tmp_path):
    files = {"app/main.c": '#include "pico/stdlib.h"\nint main() { gpio_set_function(9, GPIO_FUNC_UART); }\n'}
    result = held(tmp_path, files, board("pico"))
    assert result.state == "unknown"
    assert "never the net TX" in result.headline


def test_nets_that_the_code_never_uses(tmp_path):
    result = simple(tmp_path, "#define LED 9", board("uno"), "pinMode(LED, OUTPUT);")
    assert any("BTN" in x for x in result.unused)
    assert not any("LED" in x.split(":")[1] for x in result.unused)


def test_what_was_not_read_keeps_the_answer_open(tmp_path):
    result = simple(tmp_path, "#define LED 9", board("uno"), "pinMode(LED, OUTPUT); pinMode(random(4), INPUT);")
    assert result.state == "unknown"
    assert result.not_read


def test_a_pin_without_a_name_is_not_taken_as_right(tmp_path):
    assert simple(tmp_path, "", board("uno"), "pinMode(9, OUTPUT);").state == "unknown"


def test_no_pins_and_no_controller(tmp_path):
    assert simple(tmp_path, "int x;", board("uno")).state == "unknown"
    result = simple(tmp_path, "#define LED 9", design(two("R1", "1k", "A", "B")), "pinMode(LED, OUTPUT);")
    assert (result.state, result.chips) == ("unknown", [])


def test_several_controllers(tmp_path):
    lib, value, _ = CHIPS["uno"]
    d = design(*board("uno").parts, chip(lib, value, {"24": "X"}, ref="U9"))
    result = simple(tmp_path, "#define LED 9", d, "pinMode(LED, OUTPUT);")
    assert (result.state, [x.ref for x in result.chips]) == ("unknown", ["U1", "U9"])
    assert simple(tmp_path, "#define LED 9", d, "pinMode(LED, OUTPUT);", ref="U1").state == "yes"
    assert "not a controller" in simple(tmp_path, "#define LED 9", d, "", ref="R1").headline


# Bringup writes pin tables for firmware. The same pins must come back.


@pytest.mark.parametrize(
    ("name", "kind", "file", "use"),
    [
        ("avr", "arduino", "ino", "arduino"), ("uno", "arduino", "ino", "arduino"), ("nano", "arduino", "ino", "arduino"), ("esp32", "arduino", "ino", "arduino"),
        ("s3", "arduino", "ino", "arduino"), ("rp2040", "arduino", "ino", "arduino"), ("stm32", "arduino", "ino", "arduino"), ("esp32", "micropython", "py", "py"),
        ("pico", "micropython", "py", "py"), ("stm32", "micropython", "py", "py"),
    ],
)  # fmt: skip
def test_the_tables_of_bringup_come_back(tmp_path, name, kind, file, use):
    d = board(name)
    chips = bringup_controllers(Circuit(d, {}))
    made = make(kind, chips, "demo")
    text = made if isinstance(made, str) else made[1] if isinstance(made, tuple) else made.text
    want = {r.net: r.number for r in chips[0].rows if r.net and r.code}
    names = {r.label: r.net for r in chips[0].rows if r.net and r.code}
    if use == "py":
        lines = "\n".join(f"p{i} = Pin(board_pins.{n}, Pin.IN)" for i, n in enumerate(names))
        files = {"app/board_pins.py": text, "app/main.py": f"from machine import Pin\nimport board_pins\n{lines}\n"}
    else:
        lines = " ".join(f"pinMode(BOARD_{n}, INPUT);" for n in names)
        files = {"app/pins.h": text, "app/app.ino": f'#include "pins.h"\nvoid setup() {{ {lines} }}\nvoid loop() {{}}\n'}
    program = read(tmp_path, write(tmp_path, files))
    assert len(program.pins) == len(want) >= 8
    c = Circuit(d, {})
    who, family = controllers(c)[0]
    places = Mapper(c, who, family, program, None)
    back = {}
    for p in program.pins:
        at = places.place(p)
        assert at.pins, (p.raw, at.why)
        back[c.net(who, at.pins[0])] = at.pins[0].number
    assert back == want


# The tables against other sources.


def test_tables_against_the_symbols():
    """KiCad prints D and A numbers on its symbols of the Arduino boards, and bus names beside some."""
    data = json.loads((Path(read.__code__.co_filename).parent / "tables.json").read_text())["tables"]
    uno = {}
    for _, name, _ in symbol("MCU_Module:Arduino_UNO_R3"):
        for a in name.split("/"):
            for b in name.split("/"):
                uno.setdefault(a, set()).add(b)
    names = data["standard"]["names"]
    assert names["SDA"] == names["A4"] and "A4" in uno["SDA"]
    assert names["SCL"] == names["A5"] and "A5" in uno["SCL"]
    assert names["RX"] == names["0"] and "RX" in uno["D0"]
    leo = data["leonardo"]["names"]
    assert leo["SDA"] == leo["2"] and leo["SCL"] == leo["3"]
    nora = data["arduino_nano_nora"]["names"]
    for _, name, _ in symbol("MCU_Module:Arduino_Nano_ESP32"):
        said = [{"COPI": "MOSI", "CIPO": "MISO", "CS": "SS"}.get(x, x) for x in name.split("/")]
        known = {nora[x] for x in said if x in nora}
        assert len(known) <= 1, name


def test_esp_names_against_the_symbols():
    """The chip symbols of KiCad name some pins twice, once by GPIO number."""
    from freppy.features.bringup.pins import codes_of
    from freppy.features.firmware.chip import _data

    seen = 0
    for lib, key in (("MCU_Espressif:ESP32-C3", "esp32c3"), ("MCU_Espressif:ESP32-S3", "esp32s3"), ("RF_Module:ESP32-WROOM-32E", "esp32")):
        for _, name, _ in symbol(lib):
            gpio = [x for x in codes_of(name) if x.startswith("GPIO")]
            for token in name.split("/"):
                token = {"TXD0": "U0TXD", "RXD0": "U0RXD"}.get(token, token)
                if gpio and token in _data()["esp"][key]:
                    assert gpio[0] == f"GPIO{_data()['esp'][key][token]}", name
                    seen += 1
    assert seen >= 2


def test_boards_by_either_name():
    assert table_named("esp32dev").key == "esp32"
    assert table_named("ESP32-S3-DevKitC-1").key == "esp32s3"
    assert table_named("") is None


# The untidy programs on boards that are wired as the running program needs them, and with two nets exchanged.

UNTIDY = {
    "uno_weather": "uno", "uno_robot": "uno", "uno_macros": "uno", "uno_registers": "avr", "esp32_greenhouse": "esp32", "idf_sensor": "esp32",
    "mpy_esp32": "esp32", "pico_logger": "rp2040", "mpy_pico": "pico", "cpy_pico": "pico", "stm32duino": "stm32", "mpy_stm32": "stm32", "s3_boards": "s3",
}  # fmt: skip
CODE = Path(__file__).parent / "code"


def number_of(on, raw):
    """The package pin that carries this name in the symbol."""
    if on in {"uno", "avr"} and raw.isdigit():
        raw = f"D{raw}"
    raw = f"P{raw}" if on == "stm32" and raw[0] != "P" else raw
    return next(n for n, name, _ in symbol(CHIPS[on][0]) if {raw, f"IO{raw}", f"GPIO{raw}"} & set(name.replace("_", "/").split("/")))


def wired(on, nets):
    lib, value, _ = CHIPS[on]
    parts = [chip(lib, value, nets)]
    for i, net in enumerate(sorted(set(nets.values())), 1):
        parts.append(two(f"J{i}", "Conn", net, "GND", "Connector:Conn_01x02"))
        parts[-1].pins[0].name, parts[-1].pins[1].name = "Pin_1", "Pin_2"
    return design(*parts)


@pytest.mark.parametrize("name", sorted(UNTIDY))
def test_untidy_programs(name):
    on = UNTIDY[name]
    truth = [x.split()[0] for x in json.loads((Path(__file__).parent / "truth.json").read_text())[name]]
    places = {raw: number_of(on, raw) for raw in truth}
    called = {}
    for p in read(CODE, name).pins:
        raw = p.raw.removeprefix("GPIO_NUM_")
        raw = raw[2:] if on == "uno" and p.numbering == "port" else raw
        called.setdefault(raw, p.name or p.role or f"X{raw}")
    nets, taken = {}, set()
    for raw, number in places.items():
        net = called[raw]
        while net in taken:
            net += "_2"
        taken.add(net)
        nets[number] = net
    good = compare(CODE, wired(on, nets), {}, Ask(path=name))
    assert good.state != "no", good.headline
    assert {r.number for r in good.rows if r.number} == set(places.values())
    numbers = sorted(nets)
    for i, a in enumerate(numbers):
        for b in numbers[i + 1 :]:
            turned = nets | {a: nets[b], b: nets[a]}
            assert compare(CODE, wired(on, turned), {}, Ask(path=name)).state != "yes", (nets[a], nets[b])
