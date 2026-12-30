from __future__ import annotations

import re

from ...checks import names

ANSWER = {"yes": "No fault found", "no": "Does not match", "unknown": "Cannot be known"}
NOT_COMPARED = (
    "Not compared: voltage levels, pull-ups, addresses, speeds, which timer or bus block a pin can use, "
    "and whether the program does what you want."
)

# Words that mean the same thing on a board.
_SAME = [
    ("LED", "LEDS LAMP LIGHT LT BLINK PIXEL PIXELS NEOPIXEL NEOPIXELS WS2812 WS2812B SK6812 STRIP RGB HEARTBEAT"),
    ("BUTTON", "BTN BTNS BUTTONS KEY KEYS SW SWITCH PUSH TASTER BOOT USERBTN"),
    ("BUZZER", "BEEP BEEPER BUZZ SPEAKER SPK PIEZO TONE"), ("RELAY", "RLY RELAIS RELAYS REL"),
    ("MOTOR", "MOT MTR MOTORS"), ("TEMP", "TEMPERATURE THERM THERMISTOR NTC DS18B20 ONEWIRE OW 1WIRE THERMO DQ"),
    ("DHT", "DHT11 DHT22 AM2302 HUMIDITY HUM"), ("BATTERY", "BAT VBAT BATT BATTERY AKKU"), ("INT", "IRQ INTERRUPT INTN NINT INTB DRDY"),
    ("CS", "NCS SS NSS CSN SSEL CHIPSELECT CE"), ("RESET", "RST NRST RSTN RES NRESET"), ("DC", "RS A0DC"),
    ("SERVO", "SERVOS SRV"), ("FAN", "FANS COOLER VENT"), ("PUMP", "PUMPS"), ("HEATER", "HEAT HEATING HTR"), ("ENABLE", "EN ENA ENB"),
    ("TRIG", "TRIGGER"), ("ECHO", ""), ("RED", "R"), ("GREEN", "GRN G"), ("BLUE", "BLU B"), ("YELLOW", "YEL YLW"), ("LEFT", "L LFT"),
    ("RIGHT", "RGT"), ("POT", "POTI POTENTIOMETER TRIM"), ("LDR", "PHOTO LIGHTSENSOR"), ("DIR", "DIRECTION"), ("STEP", "STP"),
    ("SOIL", "MOISTURE"), ("PIR", "MOTION"), ("SD", "SDCARD"), ("DISPLAY", "OLED LCD TFT SCREEN SSD1306"),
]  # fmt: skip
_MEANS = {w: first for first, rest in _SAME for w in [first, *rest.split()]}
_EMPTY = {
    "PIN", "PINS", "GPIO", "NUM", "IO", "PORT", "GP", "NET", "THE", "TO", "OF", "ON", "OFF", "IN", "OUT", "OUTPUT", "INPUT", "MY", "IS",
    "K", "KPIN", "CONFIG", "BOARD", "USER", "USR", "DEV", "DEFAULT", "NUMBER", "PAD", "SIG", "SIGNAL", "DATA", "D", "A", "P", "N", "Q",
    "S", "V", "I", "O", "X", "Y", "Z", "AND", "FOR", "MAIN", "GEN", "SMALL", "C", "M", "E", "ANODE", "CATHODE", "DEVICE", "BLOCK",
    "PWM", "ADC", "ANALOG", "DIGITAL", "CONN", "CONNECTOR", "ACTIVE", "HIGH", "LOW", "GPIOS", "AIN", "DIN", "DOUT",
    "VCC", "VDD", "VSS", "GND", "GNDA", "VDDA", "SENSE", "DIV", "LEVEL", "VOLTAGE", "DRV", "CTRL", "CTL", "GENERIC", "SYMBOL", "CELL",
}  # fmt: skip
_BUS = {
    "SDA": "SDA", "SCL": "SCL", "MOSI": "MOSI", "COPI": "MOSI", "SDI": "", "SDO": "", "MISO": "MISO", "CIPO": "MISO", "SCK": "SCK", "SCLK": "SCK",
    "CLK": "", "TX": "TX", "TXD": "TX", "RX": "RX", "RXD": "RX", "RTS": "RTS", "CTS": "CTS",
}  # fmt: skip


# IN1 of a driver is a name, IN alone is a direction.
_INPUTS = {"IN": "IN", "AIN": "IN", "BIN": "BIN"}


def split(text: str) -> list[str]:
    """LED_red2 and ledRed2 are LED, RED and 2."""
    text = re.sub(r"~?\{([^}]*)\}", r"\1", text)
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    out = []
    for word in re.split(r"[^A-Za-z0-9]+", text):
        up = word.upper()
        if up in _MEANS or up in _BUS or not up:
            out.append(up)
            continue
        out += re.findall(r"[A-Z]+|\d+", up)
    return [w for w in out if w]


_LETTER = set("ABCDEFWXYZ")


def meaning(text: str) -> tuple[set[str], set[str]]:
    """What a name says: its words, and the numbers and letters that tell like things apart."""
    said, marks = set(), set()
    pieces = split(text)
    for w, after in zip(pieces, [*pieces[1:], ""], strict=False):
        if w.isdigit():
            marks.add(str(int(w)))
        elif w in _BUS:
            said.add(_BUS[w] or w)
        elif w in _MEANS and (len(w) > 1 or len(pieces) > 1):
            said.add(_MEANS[w])
        elif w in _LETTER and not after.isdigit():
            marks.add(w)
        elif w in _INPUTS and after.isdigit():
            said.add(_INPUTS[w])
        elif w not in _EMPTY:
            said.add(w)
    return said, marks


def literal(text: str) -> frozenset[str]:
    """The words of a name as they are written, without turning them into others."""
    return frozenset(w for w in split(text) if w not in _EMPTY)


def net_text(net: str | None) -> str:
    if not net or names.is_auto(net):
        return ""
    return names.leaf(net)
