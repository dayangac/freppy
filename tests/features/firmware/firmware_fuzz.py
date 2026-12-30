"""Random boards and programs. The board and the code are drawn from the same or from a changed assignment, so the truth is known."""

import re

from firmware_board import CHIPS, chip, design, part, symbol, two

# Signal: way, names in the code, names of the net ("" is a net without a name of its own).
SIGNALS = {
    "led_r": ("out", ["LED_RED", "redLed", "LED_PIN_R", "ledPin", "pin1"], ["LED_R", "LED_RED", "STAT_RED", ""]),
    "led_g": ("out", ["LED_GREEN", "greenLed", "LED_G", "led2", "ok"], ["LED_G", "LED_GREEN", "STAT_GRN", ""]),
    "btn_a": ("in", ["BTN_A", "buttonA", "KEY1", "startButton"], ["BTN_A", "SW1", "KEY_START", ""]),
    "btn_b": ("in", ["BTN_B", "buttonB", "KEY2", "stopButton"], ["BTN_B", "SW2", "KEY_STOP", ""]),
    "relay": ("out", ["RELAY", "RELAY_PIN", "pumpRelay", "K1_DRV"], ["RELAY", "RLY", "PUMP_EN", ""]),
    "in1": ("out", ["MOTOR_IN1", "AIN1", "motorA1", "M_FWD"], ["MOT_IN1", "AIN1", ""]),
    "in2": ("out", ["MOTOR_IN2", "AIN2", "motorA2", "M_REV"], ["MOT_IN2", "AIN2", ""]),
    "fault": ("in", ["nFAULT", "MOTOR_FAULT", "drvFault"], ["NFAULT", "MOT_FAULT", ""]),
    "cs": ("out", ["TFT_CS", "LCD_CS", "displayCs"], ["TFT_CS", "LCD_CS", "SPI_CS"]),
    "dc": ("out", ["TFT_DC", "LCD_DC", "displayDc"], ["TFT_DC", "LCD_DC", "LCD_RS"]),
    "bat": ("adc", ["VBAT_SENSE", "batteryPin", "BAT_ADC"], ["VBAT_SENSE", "BAT_DIV", ""]),
    "sda": ("bus", ["I2C_SDA", "SDA_PIN"], ["SDA", "I2C_SDA", ""]), "scl": ("bus", ["I2C_SCL", "SCL_PIN"], ["SCL", "I2C_SCL", ""]),
    "tx": ("bus", ["GPS_TX", "TX_PIN"], ["GPS_RXD", "UART_TX", ""]), "rx": ("bus", ["GPS_RX", "RX_PIN"], ["GPS_TXD", "UART_RX", ""]),
}  # fmt: skip
# Package pins that a random board may use, with the number in the code. All are plain in-and-outputs.
FREE = {
    "esp32": {str(n): c for n, c in [(26, 4), (29, 5), (14, 12), (16, 13), (13, 14), (23, 15), (27, 16), (28, 17), (30, 18), (31, 19), (33, 21), (36, 22), (37, 23), (10, 25), (11, 26), (12, 27), (8, 32), (9, 33), (24, 2)]},
    "s3": {str(n): c for n, c in [(39, 1), (38, 2), (4, 4), (5, 5), (6, 6), (7, 7), (12, 8), (17, 9), (18, 10), (19, 11), (20, 12), (21, 13), (22, 14), (8, 15), (9, 16), (10, 17), (11, 18), (23, 21), (31, 38)]},
    "rp2040": {str(n): c for n, c in [(2, 0), (3, 1), (4, 2), (5, 3), (6, 4), (7, 5), (8, 6), (9, 7), (11, 8), (12, 9), (13, 10), (14, 11), (15, 12), (16, 13), (17, 14), (18, 15), (27, 16), (28, 17), (38, 26)]},
    "stm32": {str(n): c for n, c in [(10, "PA0"), (11, "PA1"), (12, "PA2"), (13, "PA3"), (14, "PA4"), (15, "PA5"), (16, "PA6"), (17, "PA7"), (18, "PB0"), (19, "PB1"), (21, "PB10"), (22, "PB11"), (25, "PB12"), (26, "PB13"), (27, "PB14"), (28, "PB15"), (42, "PB6"), (43, "PB7"), (45, "PB8")]},
}  # fmt: skip


def rows():
    """The hand-written pairs against the symbols."""
    for name, free in FREE.items():
        said = {n: x for n, x, _ in symbol(CHIPS[name][0])}
        for number, code in free.items():
            yield name, number, code, said[number]


def net_names(rnd, at, name):
    said = {n: x.split("/")[0] for n, x, _ in symbol(CHIPS[name][0])}
    return {s: rnd.choice(SIGNALS[s][2]) or f"Net-(U1-{said[n]})" for s, n in at.items()}


def board(name, at, n):
    """`at` maps a signal to a package pin, `n` to a net name."""
    lib, value, _ = CHIPS[name]
    g = {s: n.get(s, f"NC_{s}") for s in SIGNALS}
    return design(
        chip(lib, value, {at[s]: n[s] for s in at}),
        two("R1", "1k", g["led_r"], "Net-(D1-A)"), part("D1", "RED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"),
        two("R2", "1k", g["led_g"], "Net-(D2-A)"), part("D2", "GREEN", {"1": ("K", "GND"), "2": ("A", "Net-(D2-A)")}, "Device:LED"),
        two("SW1", "START", g["btn_a"], "GND", "Switch:SW_Push"), two("SW2", "STOP", g["btn_b"], "GND", "Switch:SW_Push"),
        part("Q1", "2N7002", {"1": ("G", g["relay"], "input"), "2": ("S", "GND"), "3": ("D", "Net-(K1-Pad1)")}, "Transistor_FET:2N7002"),
        part("K1", "G5Q-1A", {"1": ("~", "Net-(K1-Pad1)"), "2": ("~", "+5V"), "3": ("~", "Net-(J9-Pin_1)"), "4": ("~", "Net-(J9-Pin_2)")}, "Relay:G5Q-1A"),
        part("U5", "DRV8833", {"16": ("AIN1", g["in1"], "input"), "15": ("AIN2", g["in2"], "input"), "8": ("~{FAULT}", g["fault"], "open_collector"), "12": ("VM", "+5V", "power_in"), "13": ("GND", "GND", "power_in")}, "Driver_Motor:DRV8833PW"),
        part("J3", "Display", {"1": ("Pin_1", "GND"), "2": ("Pin_2", "+3V3"), "3": ("Pin_3", g["cs"]), "4": ("Pin_4", g["dc"])}, "Connector:Conn_01x04"),
        two("R5", "100k", g["bat"], "VBAT"), two("R6", "100k", g["bat"], "GND"), two("BT1", "LiPo", "VBAT", "GND", "Device:Battery_Cell"),
        part("U3", "24LC02", {"5": ("SDA", g["sda"], "bidirectional"), "6": ("SCL", g["scl"], "input"), "8": ("VCC", "+3V3", "power_in"), "4": ("GND", "GND", "power_in")}, "Memory_EEPROM:24LC02"),
        part("U4", "NEO-6M", {"1": ("RXD", g["tx"], "input"), "2": ("TXD", g["rx"], "output"), "3": ("VCC", "+3V3", "power_in"), "4": ("GND", "GND", "power_in")}, "RF_GPS:NEO-6M"),
    )  # fmt: skip


def program(rnd, name, pins, plain=False):
    """An Arduino sketch in a random hand, or in a tidy one if `plain`. `pins` maps a signal to what the code writes."""
    called = {s: rnd.choice(SIGNALS[s][1][:2] if plain else SIGNALS[s][1]) for s in pins}
    used = set()
    for s, x in called.items():
        while x in used:
            x += "_"
        used.add(x)
        called[s] = x
    head, setup, loop = ["#include <Arduino.h>", "#include <Wire.h>"], [], []
    bare = {s for s in pins if rnd.random() < 0.08 and not plain}
    say = {s: str(p) if s in bare else called[s] for s, p in pins.items()}
    for s, p in pins.items():
        if s not in bare:
            head.append(rnd.choice(["#define {} {}", "const int {} = {};", "static constexpr uint8_t {} = {};", "enum {{ {} = {} }};", "#define {} ({}) // pin"]).format(called[s], p))
        way = SIGNALS[s][0]
        if way == "out":
            setup.append(f"pinMode({say[s]}, OUTPUT);")
            loop.append(rnd.choice(["digitalWrite({}, HIGH);", "analogWrite({}, 100);", "digitalWrite({}, !digitalRead({}));"]).replace("{}", say[s]))
        elif way == "in":
            setup.append(f"pinMode({say[s]}, {rnd.choice(['INPUT_PULLUP', 'INPUT'])});")
            loop.append(f"if (digitalRead({say[s]}) == LOW) delay(5);")
        elif way == "adc":
            loop.append(f"int v = analogRead({say[s]});")
    if "sda" in pins:
        setup.append(f"Wire.setSDA({say['sda']}); Wire.setSCL({say['scl']}); Wire.begin();" if name != "esp32" and name != "s3" else f"Wire.begin({say['sda']}, {say['scl']});")
    if "tx" in pins:
        setup.append(f"Serial1.begin(9600, SERIAL_8N1, {say['rx']}, {say['tx']});" if name in {"esp32", "s3"} else f"Serial1.setTX({say['tx']}); Serial1.setRX({say['rx']}); Serial1.begin(9600);")
    rnd.shuffle(head[2:])
    return {"app/app.ino": "\n".join([*head, "void setup() {", *setup, "}", "void loop() {", *loop, "}", ""])}


def draw(rnd, wrong, plain=False):
    """(chip, program, board, what was changed)."""
    name = rnd.choice(sorted(FREE))
    signals = [s for s in SIGNALS if rnd.random() < 0.75]
    for a, b in (("sda", "scl"), ("tx", "rx")):
        signals = [s for s in signals if s not in {a, b}] + ([a, b] if a in signals else [])
    if len(signals) < 2:
        signals = ["led_r", "led_g"]
    places = rnd.sample(sorted(FREE[name]), len(signals) + 1)
    at = dict(zip(signals, places, strict=False))
    adc = {"esp32": {"8", "9", "10", "11", "12"}, "s3": {"39", "38", "4", "5", "6"}, "rp2040": {"38"}, "stm32": {"10", "11", "12", "13", "14"}}
    if at.get("bat") and at["bat"] not in adc[name]:
        del at["bat"]
        signals.remove("bat")
        if len(signals) < 2:
            return draw(rnd, wrong, plain)
    code = dict(at)
    what = ""
    if wrong:
        kind = rnd.choice(["swap", "open", "same", "turn"])
        a, b = rnd.sample(signals, 2)
        if kind == "swap":
            code[a], code[b] = code[b], code[a]
        elif kind == "open":
            code[a] = places[-1]
        elif kind == "same":
            code[a] = code[b]
        else:
            some = rnd.sample(signals, min(3, len(signals)))
            for x, y in zip(some, some[1:] + some[:1], strict=True):
                code[x] = at[y]
        what = f"{kind} {a} {b}"
    wired = net_names(rnd, at, name)
    if len(set(wired.values())) < len(wired):
        return draw(rnd, wrong, plain)
    return name, program(rnd, name, {s: FREE[name][n] for s, n in code.items()}, plain), board(name, at, wired), what


__all__ = ["draw", "re", "rows"]
