"""Boards for the tests. The chip pins come from the KiCad symbols, the number tables below were written by hand."""

from functools import cache

from freppy.author.symbols import load_symbol
from freppy.models import Design, Net, Node, Part, Pin


def part(ref, value, pins, lib=""):
    """`pins` maps a number to (name, net) or (name, net, type)."""
    made = [Pin(number=n, name=p[0], net=p[1], etype=p[2] if len(p) > 2 else "passive") for n, p in pins.items()]
    return Part(ref=ref, value=value, lib_id=lib, pins=made)


def two(ref, value, a, b, lib=""):
    return part(ref, value, {"1": ("~", a), "2": ("~", b)}, lib)


def design(*parts):
    nets = {}
    for p in parts:
        for pin in p.pins:
            if pin.net:
                nets.setdefault(pin.net, []).append(Node(ref=p.ref, pin=pin.number))
    return Design(name="demo", format="kicad", source="demo.kicad_sch", parts=list(parts), nets=[Net(name=n, nodes=x) for n, x in nets.items()])


@cache
def symbol(lib):
    return [(p.number, p.name, p.etype) for p in load_symbol(lib).pins]


def chip(lib, value, wired, ref="U1"):
    """`wired` maps package pins to nets. Supply pins get their net from their type."""
    pins = {}
    for number, name, etype in symbol(lib):
        up = name.upper()
        net = wired.get(number)
        if net is None and ("GND" in up or "VSS" in up):
            net = "GND"
        elif net is None and up in {"VDD", "VCC", "3V3", "IOVDD", "AVCC", "VDDA", "+5V", "DVDD", "VBAT"}:
            net = "+3V3"
        pins[number] = (name, net, etype)
    return part(ref, value, pins, lib)


# Signal of the board to package pin, for each chip. Every row was looked up in the symbol by hand.
# Then what a program writes for that pin.
AVR = {
    "LED": ("17", "13", "PB5"), "BTN": ("32", "2", "PD2"), "BUZZER": ("1", "3", "PD3"), "SDA": ("27", "A4", "PC4"), "SCL": ("28", "A5", "PC5"),
    "TX": ("2", "4", "PD4"), "RX": ("9", "5", "PD5"), "POT": ("23", "A0", "PC0"),
}  # fmt: skip
UNO = {
    "LED": ("24", "9", ""), "BTN": ("17", "2", ""), "BUZZER": ("18", "3", ""), "SDA": ("13", "A4", ""), "SCL": ("14", "A5", ""),
    "TX": ("19", "4", ""), "RX": ("20", "5", ""), "POT": ("9", "A0", ""),
}  # fmt: skip
NANO = {
    "LED": ("12", "9", ""), "BTN": ("5", "2", ""), "BUZZER": ("6", "3", ""), "SDA": ("23", "A4", ""), "SCL": ("24", "A5", ""),
    "TX": ("7", "4", ""), "RX": ("8", "5", ""), "POT": ("19", "A0", ""),
}  # fmt: skip
WROOM = {
    "LED": ("26", "4", ""), "BTN": ("30", "18", ""), "BUZZER": ("37", "23", ""), "SDA": ("33", "21", ""), "SCL": ("36", "22", ""),
    "TX": ("28", "17", ""), "RX": ("27", "16", ""), "POT": ("6", "34", ""),
}  # fmt: skip
S3 = {
    "LED": ("4", "4", ""), "BTN": ("5", "5", ""), "BUZZER": ("6", "6", ""), "SDA": ("12", "8", ""), "SCL": ("17", "9", ""),
    "TX": ("10", "17", ""), "RX": ("11", "18", ""), "POT": ("39", "1", ""),
}  # fmt: skip
C3 = {
    "LED": ("5", "6", ""), "BTN": ("6", "7", ""), "BUZZER": ("10", "10", ""), "SDA": ("3", "4", ""), "SCL": ("4", "5", ""),
    "TX": ("17", "1", ""), "RX": ("18", "0", ""), "POT": ("15", "3", ""),
}  # fmt: skip
PICO = {
    "LED": ("20", "15", ""), "BTN": ("19", "14", ""), "BUZZER": ("17", "13", ""), "SDA": ("6", "4", ""), "SCL": ("7", "5", ""),
    "TX": ("11", "8", ""), "RX": ("12", "9", ""), "POT": ("31", "26", ""),
}  # fmt: skip
RP = {
    "LED": ("18", "15", ""), "BTN": ("17", "14", ""), "BUZZER": ("16", "13", ""), "SDA": ("6", "4", ""), "SCL": ("7", "5", ""),
    "TX": ("11", "8", ""), "RX": ("12", "9", ""), "POT": ("38", "26", ""),
}  # fmt: skip
STM = {
    "LED": ("15", "", "PA5"), "BTN": ("2", "", "PC13"), "BUZZER": ("18", "", "PB0"), "SDA": ("43", "", "PB7"), "SCL": ("42", "", "PB6"),
    "TX": ("12", "", "PA2"), "RX": ("13", "", "PA3"), "POT": ("11", "", "PA1"),
}  # fmt: skip
NRF = {
    "LED": ("16", "", "P0.13"), "BTN": ("14", "", "P0.11"), "BUZZER": ("17", "", "P0.14"), "SDA": ("38", "", "P0.26"),
    "SCL": ("39", "", "P0.27"), "TX": ("8", "", "P0.06"), "RX": ("10", "", "P0.08"), "POT": ("41", "", "P0.29"),
}  # fmt: skip

CHIPS = {
    "avr": ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", AVR),
    "uno": ("MCU_Module:Arduino_UNO_R3", "Arduino_UNO_R3", UNO),
    "nano": ("MCU_Module:Arduino_Nano_v3.x", "Arduino_Nano_v3.x", NANO),
    "esp32": ("RF_Module:ESP32-WROOM-32E", "ESP32-WROOM-32E", WROOM),
    "s3": ("RF_Module:ESP32-S3-WROOM-1", "ESP32-S3-WROOM-1", S3),
    "c3": ("RF_Module:ESP32-C3-WROOM-02", "ESP32-C3-WROOM-02", C3),
    "pico": ("MCU_Module:RaspberryPi_Pico", "RaspberryPi_Pico", PICO),
    "rp2040": ("MCU_RaspberryPi:RP2040", "RP2040", RP),
    "stm32": ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6", STM),
    "nrf": ("MCU_Nordic:nRF52832-QFxx", "nRF52832-QFAA", NRF),
}


def board(name, swap=(), without=(), names=None):
    """LED, button, buzzer, I2C sensor, GPS and a pot around one controller. `swap` exchanges two signals at the chip."""
    lib, value, table = CHIPS[name]
    turn = {a: b for a, b in [swap, swap[::-1]]} if swap else {}
    called = {k: k for k in table} | (names or {})
    wired = {row[0]: called[turn.get(signal, signal)] for signal, row in table.items() if signal not in without}
    n = called
    return design(
        chip(lib, value, wired),
        two("R1", "1k", n["LED"], "Net-(D1-A)"),
        part("D1", "LED", {"1": ("K", "GND"), "2": ("A", "Net-(D1-A)")}, "Device:LED"),
        two("SW1", "SW_Push", n["BTN"], "GND", "Switch:SW_Push"),
        part("BZ1", "Buzzer", {"1": ("+", n["BUZZER"]), "2": ("-", "GND")}, "Device:Buzzer"),
        part("U2", "BME280", {
            "1": ("GND", "GND", "power_in"), "2": ("CSB", "+3V3", "input"), "3": ("SDI", n["SDA"], "bidirectional"), "4": ("SCK", n["SCL"], "input"),
            "5": ("SDO", "GND", "bidirectional"), "6": ("VDDIO", "+3V3", "power_in"), "7": ("GND", "GND", "power_in"), "8": ("VDD", "+3V3", "power_in"),
        }, "Sensor:BME280"),
        part("U3", "24LC02", {"5": ("SDA", n["SDA"], "bidirectional"), "6": ("SCL", n["SCL"], "input"), "8": ("VCC", "+3V3", "power_in"), "4": ("GND", "GND", "power_in")}, "Memory_EEPROM:24LC02"),
        part("U4", "NEO-6M", {"1": ("RXD", n["TX"], "input"), "2": ("TXD", n["RX"], "output"), "3": ("VCC", "+3V3", "power_in"), "4": ("GND", "GND", "power_in")}, "RF_GPS:NEO-6M"),
        part("RV1", "10k", {"1": ("1", "+3V3"), "2": ("2", n["POT"]), "3": ("3", "GND")}, "Device:R_Potentiometer"),
        two("R2", "4k7", n["SDA"], "+3V3"),
        two("R3", "4k7", n["SCL"], "+3V3"),
    )  # fmt: skip
