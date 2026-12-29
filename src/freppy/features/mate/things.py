from __future__ import annotations

import re

from ..bringup.signals import word
from .model import Entry, Thing, Variant

DAY = "2026-12-29"
_SUPPLY = re.compile(r"VCC\w*|VDD\w*|VIN|V\+|\+|VBUS|PWR|POWER|\+?\d+V\d*|3V3|VREF|VTREF|IOREF")
_NONE = re.compile(r"NC|N/C|-|NONE|KEY|EMPTY")


def _t(number: int, name: str, role: str, **more) -> Thing:
    return Thing(number=str(number), name=name, role=role, **more)


def _row(*pins: Thing) -> list[Thing]:
    return list(pins)


def _gnd(n: int, name: str = "GND") -> Thing:
    return _t(n, name, "GND", needed=True)


def _takes(n: int, low: float | None, high: float | None, name: str = "VCC") -> Thing:
    return _t(n, name, "VCC", low=low, high=high, needed=True)


def _sig(n: int, name: str, role: str, way: str = "both", **more) -> Thing:
    return _t(n, name, role, way=way, needed=more.pop("needed", True), **more)


# Raspberry Pi

_PI = {
    1: "3V3", 2: "5V", 3: "GPIO2", 4: "5V", 5: "GPIO3", 7: "GPIO4", 8: "GPIO14", 10: "GPIO15", 11: "GPIO17",
    12: "GPIO18", 13: "GPIO27", 15: "GPIO22", 16: "GPIO23", 17: "3V3", 18: "GPIO24", 19: "GPIO10", 21: "GPIO9",
    22: "GPIO25", 23: "GPIO11", 24: "GPIO8", 26: "GPIO7", 27: "ID_SD", 28: "ID_SC", 29: "GPIO5", 31: "GPIO6",
    32: "GPIO12", 33: "GPIO13", 35: "GPIO19", 36: "GPIO16", 37: "GPIO26", 38: "GPIO20", 40: "GPIO21",
}  # fmt: skip
_PI_BUS = {
    3: ("SDA", "both"), 5: ("SCL", "both"), 8: ("TX", "out"), 10: ("RX", "in"), 19: ("MOSI", "out"),
    21: ("MISO", "in"), 23: ("SCK", "out"), 24: ("CS", "out"), 26: ("CS", "out"), 27: ("SDA", "both"), 28: ("SCL", "both"),
}  # fmt: skip


def _pi_pins() -> list[Thing]:
    pins = []
    for n in range(1, 41):
        name = _PI.get(n, "GND")
        if name == "GND":
            pins.append(_t(n, name, "GND"))
        elif name in {"3V3", "5V"}:
            pins.append(_t(n, name, "VCC", gives=3.3 if name == "3V3" else 5.0))
        else:
            role, way = _PI_BUS.get(n, ("GPIO", "both"))
            pins.append(_t(n, name, role, way=way))
    return pins


# Arduino Uno: the four sockets, each numbered from its own pin 1.

_UNO_SOURCE = "https://docs.arduino.cc/resources/datasheets/A000066-datasheet.pdf"
UNO = {
    "power": _row(
        _t(1, "NC", "NC"), _t(2, "IOREF", "VCC", gives=5.0), _t(3, "RESET", "RESET", way="in"), _t(4, "3V3", "VCC", gives=3.3),
        _t(5, "5V", "VCC", gives=5.0), _t(6, "GND", "GND"), _t(7, "GND", "GND"), _t(8, "VIN", "VIN"),
    ),
    "analog": _row(
        *(_t(i + 1, f"A{i}", "GPIO") for i in range(4)), _t(5, "A4/SDA", "SDA"), _t(6, "A5/SCL", "SCL"),
    ),
    "high": _row(
        _t(1, "SCL", "SCL"), _t(2, "SDA", "SDA"), _t(3, "AREF", "AREF"), _t(4, "GND", "GND"), _t(5, "D13/SCK", "SCK", way="out"),
        _t(6, "D12/MISO", "MISO", way="in"), _t(7, "D11/MOSI", "MOSI", way="out"), _t(8, "D10/SS", "CS"), _t(9, "D9", "GPIO"), _t(10, "D8", "GPIO"),
    ),
    "low": _row(
        *(_t(i + 1, f"D{7 - i}", "GPIO") for i in range(6)), _t(7, "D1/TX", "TX", way="out"), _t(8, "D0/RX", "RX", way="in"),
    ),
}  # fmt: skip

# Pin 1 of each socket and the holes, seen from above, in mm. Measured in the Uno template of KiCad 9.
UNO_AT = {
    "power": (27.94, 50.8),
    "analog": (50.8, 50.8),
    "high": (18.8, 2.54),
    "low": (45.72, 2.54),
}
UNO_NAMES = {
    "power": "power",
    "analog": "analog",
    "high": "digital, 10 pins",
    "low": "digital, 8 pins",
}
UNO_HOLES = [(15.24, 2.54), (13.97, 50.8), (66.04, 17.78), (66.04, 45.72)]
# The holes of a HAT from pin 1 of the header, from the drawing hat-board-mechanical.pdf.
PI_HOLES = [(-4.87, -1.27), (53.13, -1.27), (-4.87, 47.73), (53.13, 47.73)]


def _qt(low: float, high: float) -> list[Thing]:
    return _row(_gnd(1), _takes(2, low, high), _sig(3, "SDA", "SDA"), _sig(4, "SCL", "SCL"))


def _four(first: str, low: float, high: float, bus: str) -> list[Thing]:
    power = [_takes(1, low, high), _gnd(2)] if first == "VCC" else [_gnd(1), _takes(2, low, high)]
    a, b = bus.split()
    return [*power, _sig(3, a, a), _sig(4, b, b)]


def _grove(a: Thing, b: Thing) -> list[Thing]:
    # The module may be made for either voltage; which one is printed on it.
    return [a, b, _takes(3, 3.3, 5.0), _gnd(4)]


def _swd(numbers: dict[int, str]) -> list[Thing]:
    kinds = {
        "VCC": _t(0, "VCC", "VREF"), "GND": _t(0, "GND", "GND"), "SWDIO": _sig(0, "SWDIO", "SWDIO"),
        "SWCLK": _sig(0, "SWCLK", "SWCLK", "out"), "SWO": _t(0, "SWO", "SWO", way="in"), "RESET": _t(0, "nRESET", "RESET", way="out"),
        "NC": _t(0, "NC", "NC"), "TDI": _t(0, "TDI", "TDI", way="out"), "DET": _t(0, "GNDDetect", "GND"),
    }  # fmt: skip
    return [kinds[k].model_copy(update={"number": str(n)}) for n, k in numbers.items()]


_SERVO = "https://www.pololu.com/blog/16/electrical-characteristics-of-servos-and-introduction-to-the-servo-control-interface"
_SERVO_SAYS = (
    "Power is in the middle. The page defines no pin 1: ground is the black or brown wire."
)

ENTRIES: list[Entry] = [
    Entry(
        id="qwiic", title="Qwiic or STEMMA QT", group="Sensors", join="cable", pitch=1.0, plug=r"JST_SH", plug_name="JST SH, 1.0 mm",
        variants=[
            Variant(remark="The page gives this order without pin numbers.", id="qwiic", title="Qwiic (3.3 V)", pins=_qt(3.3, 3.3), level=3.3, bears=3.3, source="https://www.sparkfun.com/qwiic", read_on=DAY),
            Variant(id="stemma", title="STEMMA QT (3 to 5 V)", pins=_qt(3.0, 5.0), bears=5.0, source="https://learn.adafruit.com/introducing-adafruit-stemma-qt/technical-specs", read_on=DAY),
        ],
    ),
    Entry(
        id="stemma4", title="STEMMA, 4 pins (JST PH, 2 mm)", group="Sensors", join="cable", pitch=2.0, plug=r"JST_PH", plug_name="JST PH, 2.0 mm",
        variants=[
            Variant(
                id="stemma4", title="STEMMA I2C", bears=5.0, source="https://learn.adafruit.com/introducing-adafruit-stemma-qt/technical-specs", read_on=DAY,
                pins=_row(_sig(1, "SCL", "SCL"), _sig(2, "SDA", "SDA"), _takes(3, 3.0, 5.0, "V+"), _gnd(4)),
                remark="The other way round than STEMMA QT.",
            )
        ],
    ),
    Entry(
        id="grove", title="Grove module", group="Sensors", join="cable", pitch=2.0, plug=r"Grove", plug_name="Grove, 2.0 mm",
        variants=[
            Variant(id="i2c", title="I2C", pins=_grove(_sig(1, "SCL", "SCL"), _sig(2, "SDA", "SDA")), source="https://wiki.seeedstudio.com/Grove_System/", read_on=DAY),
            Variant(id="uart", title="UART", pins=_grove(_sig(1, "RX of the base", "TX", "out"), _sig(2, "TX of the base", "RX", "in")), source="https://wiki.seeedstudio.com/Grove_System/", read_on=DAY),
            Variant(id="digital", title="Digital or analog", pins=_grove(_sig(1, "signal 1", "GPIO"), _t(2, "signal 2", "GPIO")), source="https://wiki.seeedstudio.com/Grove_System/", read_on=DAY),
        ],
    ),
    Entry(
        id="oled", title="OLED display", group="Sensors", join="stack", pitch=2.54,
        variants=[
            Variant(
                id="i2c", title="4 pins, I2C: VCC GND SCL SDA", pins=_four("VCC", 3.3, 5.0, "SCL SDA"), source="https://wiki.dfrobot.com/dfr0486/", read_on=DAY,
                compare=True, remark="If yours has another order, choose the own pin order and type it.",
            ),
            Variant(
                id="spi", title="8 pins, SPI (Waveshare 0.96inch OLED A)", source="https://www.waveshare.com/0.96inch-oled-a.htm", read_on=DAY, compare=True,
                pins=_row(
                    _takes(1, 3.3, 3.3), _gnd(2), _t(3, "NC", "NC"), _sig(4, "DIN", "MOSI", "in"), _sig(5, "CLK", "SCK", "in"),
                    _sig(6, "CS", "CS", "in", strap=True), _sig(7, "D/C", "GPIO", "in"), _sig(8, "RES", "RESET", "in"),
                ),
            ),
        ],
    ),
    Entry(
        id="bme280", title="BME280 sensor module", group="Sensors", join="stack", pitch=2.54,
        variants=[
            Variant(compare=True, id="four", title="4 pins: VIN GND SCL SDA", pins=_four("VCC", 3.3, 5.0, "SCL SDA"), source="AZ-Delivery, data sheet GY-BME280, page 4", read_on=DAY),
            Variant(
                compare=True, id="six", title="6 pins: VCC GND SCL SDA CSB SDO", bears=3.6, source="Getting Started with GY-BME280, page 3", read_on=DAY,
                pins=[*_four("VCC", 1.7, 3.6, "SCL SDA"), _t(5, "CSB", "CS", way="in", strap=True), _t(6, "SDO", "ADDR", way="in", strap=True)],
            ),
            Variant(
                compare=True, id="waveshare", title="6 pins: VCC GND SDA SCL ADDR CS", source="https://www.waveshare.com/wiki/BME280_Environmental_Sensor", read_on=DAY,
                pins=[*_four("VCC", 3.3, 5.0, "SDA SCL"), _t(5, "ADDR", "ADDR", way="in", strap=True), _t(6, "CS", "CS", way="in", strap=True)],
            ),
        ],
    ),
    Entry(
        id="dht", title="DHT11 or DHT22", group="Sensors", join="stack", pitch=2.54,
        variants=[
            Variant(
                id="module", title="DHT22 module, 3 pins (Waveshare)", source="https://www.waveshare.com/wiki/DHT22_Temperature-Humidity_Sensor", read_on=DAY, compare=True,
                pins=_row(_takes(1, 3.3, 5.5), _gnd(2), _sig(3, "DOUT", "GPIO")),
            ),
            Variant(
                id="bare", title="4 pins, without a board", source="https://learn.adafruit.com/dht/connecting-to-a-dhtxx-sensor", read_on=DAY,
                pins=_row(_takes(1, 3.3, 5.0), _sig(2, "DATA", "GPIO"), _t(3, "NC", "NC"), _gnd(4)),
            )
        ],
    ),
    Entry(
        id="hcsr04", title="HC-SR04 distance sensor", group="Sensors", join="stack", pitch=2.54,
        variants=[
            Variant(
                compare=True, id="usual", title="VCC TRIG ECHO GND", level=5.0, source="https://cdn.sparkfun.com/datasheets/Sensors/Proximity/HCSR04.pdf, page 2", read_on=DAY,
                pins=_row(_takes(1, 5.0, 5.0), _sig(2, "TRIG", "TRIG", "in"), _sig(3, "ECHO", "ECHO", "out"), _gnd(4)),
            )
        ],
    ),
    Entry(
        id="servo", title="Hobby servo", group="Drives", join="stack", pitch=2.54,
        variants=[
            Variant(id="ground", title="Ground on pin 1", pins=_row(_gnd(1), _takes(2, 4.8, 6.0, "power"), _sig(3, "signal", "GPIO", "in")), source=_SERVO, read_on=DAY, remark=_SERVO_SAYS),
            Variant(id="signal", title="Signal on pin 1", pins=_row(_sig(1, "signal", "GPIO", "in"), _takes(2, 4.8, 6.0, "power"), _gnd(3)), source=_SERVO, read_on=DAY, remark=_SERVO_SAYS),
        ],
    ),
    Entry(
        id="swd10", title="SWD, 10 pins (Cortex debug)", group="Programming", join="cable", rows=2, pitch=1.27,
        variants=[
            Variant(
                id="usual", title="2 x 5 pins, 1.27 mm", source="https://www.tag-connect.com/wp-content/uploads/bsk-pdf-manager/TC2030-CTX_1.pdf", remark="The same as in the symbol of the KiCad 9 library.", read_on=DAY,
                pins=_swd({1: "VCC", 2: "SWDIO", 3: "GND", 4: "SWCLK", 5: "GND", 6: "SWO", 7: "NC", 8: "TDI", 9: "DET", 10: "RESET"}),
            )
        ],
    ),
    Entry(
        id="tc2030", title="Tag-Connect TC2030, SWD", group="Programming", join="cable", rows=2, pitch=1.27, plug=r"TC2030", plug_name="Tag-Connect TC2030",
        variants=[
            Variant(
                id="ctx", title="TC2030-CTX", source="https://www.tag-connect.com/wp-content/uploads/bsk-pdf-manager/TC2030-CTX_1.pdf", read_on=DAY,
                pins=_swd({1: "VCC", 2: "SWDIO", 3: "RESET", 4: "SWCLK", 5: "GND", 6: "SWO"}),
            )
        ],
    ),
    Entry(
        id="pi", title="Raspberry Pi, 40 pins", group="Computers", join="stack", rows=2, pitch=2.54, host=True,
        variants=[Variant(id="pi", title="40 pins", pins=_pi_pins(), level=3.3, bears=3.3, source="https://www.raspberrypi.com/documentation/computers/raspberry-pi.html", read_on=DAY)],
    ),
    Entry(
        id="uno", title="Arduino Uno", group="Computers", join="stack", pitch=2.54, host=True,
        variants=[
            Variant(id="power", title="Power socket, 8 pins", pins=UNO["power"], level=5.0, source=f"{_UNO_SOURCE}, page 9", read_on=DAY),
            Variant(id="analog", title="Analog socket, 6 pins", pins=UNO["analog"], level=5.0, source=f"{_UNO_SOURCE}, page 9", read_on=DAY),
            Variant(id="high", title="Digital socket, 10 pins", pins=UNO["high"], level=5.0, source=f"{_UNO_SOURCE}, page 9", read_on=DAY),
            Variant(id="low", title="Digital socket, 8 pins", pins=UNO["low"], level=5.0, source=f"{_UNO_SOURCE}, page 9", read_on=DAY),
        ],
    ),
]  # fmt: skip
BY_ID = {e.id: e for e in ENTRIES}

MOST_TEXT = 2000
# Pins that may stay open or be tied to a supply or ground.
_ASIDE = {"CS", "CTS", "RTS", "DTR", "INT", "RESET", "SWO"}
_SETTING = re.compile(r"ADDR?|AD\d|A\d|SDO|SEL|MODE|EN")
_VOLTS = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*V?\s*(?:-|to|\.\.)\s*(\d+(?:[.,]\d+)?)\s*V\b|(\d+)V(\d+)\b|(\d+(?:[.,]\d+)?)\s*V\b",
    re.IGNORECASE,
)


def typed(text: str, gives: bool = False) -> Entry:
    """A pin order that a person typed, such as "1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA"."""
    if len(text) > MOST_TEXT:
        raise ValueError("that text is too long for a pin order")
    pins: list[Thing] = []
    level: float | None = None
    for i, piece in enumerate(x for x in re.split(r"[,;\n]+(?!\d*\s*V\b)", text) if x.strip()):
        found = re.fullmatch(
            r"\s*(?:(?:pin\s*)?(\d{1,2})\s*[:.)=]?\s+)?(.+?)\s*", piece, re.IGNORECASE
        )
        if not found:
            raise ValueError(f"this is not a pin: {piece.strip()[:40]!r}")
        number, said = found[1] or str(i + 1), found[2][:40]
        volts = _VOLTS.search(said)
        name = _VOLTS.sub("", said, count=1).strip(" ()") if volts else said
        low = high = None
        if volts:
            nums = [
                float(x.replace(",", "."))
                for x in (
                    (volts[1], volts[2])
                    if volts[1]
                    else (f"{volts[3]}.{volts[4]}",)
                    if volts[3]
                    else (volts[5],)
                )
            ]
            low, high = min(nums), max(nums)
        bare = re.sub(r"\s+", "", name).upper()
        if re.fullmatch(r"(?:GND|GROUND|VSS|0V)\w*", bare) or (not bare and low == 0):
            pin = _t(int(number), name or "GND", "GND", needed=True)
        elif not bare or _SUPPLY.fullmatch(bare):
            pin = _t(
                int(number),
                name or said,
                "VCC",
                needed=not gives,
                **({"gives": high} if gives and high else {"low": low, "high": high}),
            )  # type: ignore[arg-type]
        elif _NONE.fullmatch(bare):
            pin = _t(int(number), name, "NC")
        else:
            role = word(bare) or "GPIO"
            way = {"TX": "out", "RX": "in"}.get(role, "both")
            aside = role in _ASIDE or bool(_SETTING.fullmatch(bare))
            pin = _sig(int(number), name, role, way, needed=not aside, strap=aside)
            level = max(level or 0, high) if high else level
        pins.append(pin)
    if not 2 <= len(pins) <= 80:
        raise ValueError("write 2 to 80 pins, such as: 1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA")
    if len({p.number for p in pins}) != len(pins):
        raise ValueError("a pin number is there twice")
    if sorted(int(p.number) for p in pins) != list(range(1, len(pins) + 1)):
        raise ValueError(f"the pins must be numbered from 1 to {len(pins)}")
    pins.sort(key=lambda p: int(p.number))
    variant = Variant(
        id="typed", title="Typed in", pins=pins, level=level, source="what was typed in"
    )
    return Entry(
        id="typed",
        title="Typed pin order",
        group="Own",
        join="stack",
        host=gives,
        variants=[variant],
    )
