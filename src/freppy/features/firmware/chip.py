from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from ...checks import names
from ...checks.circuit import Circuit
from ...models import Part, Pin
from ..bringup.pins import codes_of
from .model import CodePin, Program

_ESP = re.compile(r"ESP32[-_ ]?(S2|S3|C2|C3|C5|C6|C61|H2|P4)?(?![0-9])")
_ESP_LONG = re.compile(r"ESP32[-_ ]?(?:PICO|WROOM|WROVER|MINI|DEVKIT|D0)|ESP-?WROOM-32|ESP-?WROVER")
_STM = re.compile(r"STM32([A-Z]{1,2}\d{1,2}[A-Z0-9]{1,2})")
_AVR = re.compile(r"ATMEGA(\d+)")
_NRF = re.compile(r"NRF(5\d{3,4})")
# Pins that no program names by a number.
_SPECIAL = re.compile(
    r"~|EN\b|CHIP_PU|N?RE?SE?T|NRST|RUN\b|BOOT|XTAL|X?OSC|XIN|XOUT|XI\b|XO\b|XC\d|USB|D[+-]|U?DP\b|U?DM\b|D_[PN]|SWD|SWCLK|TESTEN|TEST|"
    r"[A-Z]*REF\b|DEC\d|DCC|ANT|RF|LNA|QSPI|VCAP|NC\b|ADC\d*\b|TOUT|UPDI|IOREF|UGND|UCAP|UVCC|B[01]\b|CS0|CAP|3V3|5V|VIN",
    re.IGNORECASE,
)


@cache
def _data() -> dict:
    return json.loads((Path(__file__).parent / "tables.json").read_text())


def text_of(part: Part) -> str:
    return f"{part.mpn or ''} {part.value} {(part.lib_id or '').rpartition(':')[2]}".upper()


def line_of(text: str) -> str:
    """The chip that a text names, without package and grade: ESP32-S3, STM32G030, ATMEGA328."""
    text = text.upper()
    if m := _STM.search(text):
        return f"STM32{m[1]}"[:9]
    if m := _ESP.search(text):
        return f"ESP32-{m[1]}" if m[1] else "ESP32"
    if _ESP_LONG.search(text):
        return "ESP32"
    if m := _AVR.search(text):
        return f"ATMEGA{m[1]}"
    if m := _NRF.search(text):
        return f"NRF{m[1]}"
    if re.search(r"ESP8266|ESP-?12", text):
        return "ESP8266"
    if m := re.search(r"RP2(?:040|350)", text):
        return m[0]
    return ""


@dataclass
class Table:
    key: str
    chip: str
    source: str
    names: dict[str, str]
    module: bool = False


def table_named(board: str) -> Table | None:
    """The table of a board, by the name that PlatformIO or the Arduino IDE gives it."""
    want = re.sub(r"[^a-z0-9]", "", board.lower())
    for key, t in _data()["tables"].items():
        if want and want in {re.sub(r"[^a-z0-9]", "", x.lower()) for x in [key, *t["boards"]]}:
            return Table(key, t["chip"], t["source"], t["names"])
    return None


def boards() -> list[str]:
    return sorted(t["boards"][0] for t in _data()["tables"].values())


_MODULES = [
    (r"NANO[-_ ]?ESP32", "arduino_nano_nora"), (r"XIAO[-_ ]?ESP32[-_ ]?C3", "XIAO_ESP32C3"), (r"XIAO[-_ ]?ESP32[-_ ]?S3", "XIAO_ESP32S3"),
    (r"XIAO[-_ ]?ESP32[-_ ]?C6", "XIAO_ESP32C6"), (r"XIAO[-_ ]?RP2040", "seeed_xiao_rp2040"), (r"PICO[-_ ]?W\b", "rpipicow"),
    (r"(?:RASPBERRY ?PI|RPI)[-_ ]?PICO(?![-_ ]?2)", "rpipico"), (r"MEGA[-_ ]?2560", "mega"), (r"LEONARDO", "leonardo"),
    (r"(?:ARDUINO|PRO)[-_ ]?MICRO", "leonardo"), (r"ARDUINO[-_ ]?UNO(?![-_ ]?(?:R4|SOCKET|GENERIC))", "standard"),
    (r"ARDUINO[-_ ]?NANO(?![-_ ]?(?:EVERY|33|RP|ESP|R4|MATTER|SOCKET|GENERIC))", "standard"), (r"(?:ARDUINO[-_ ]?|\b)PRO[-_ ]?MINI", "standard"),
]  # fmt: skip


def table_of(part: Part) -> Table | None:
    """The table that the part on the board settles by itself."""
    text = text_of(part).replace("_", " ")
    for pattern, key in _MODULES:
        if re.search(pattern, text) and not (key in {"mega", "leonardo"} and _AVR.search(text) and "ARDUINO" not in text):
            t = _data()["tables"][key]
            return Table(key, t["chip"], t["source"], t["names"], True)
    chip = line_of(text)
    for key in ("standard", "mega", "leonardo"):
        t = _data()["tables"][key]
        same = {"ATMEGA328", "ATMEGA168", "ATMEGA88", "ATMEGA48"} if key == "standard" else {t["chip"]}
        if chip in same:
            return Table(key, t["chip"], t["source"], t["names"])
    return None


def _split(name: str) -> list[str]:
    return [t for t in re.split(r"[/\s,()|{}~]+", name.upper()) if t]


@dataclass
class Place:
    """Where a pin of the code is on the chip, or why that cannot be said."""

    code: str = ""
    pins: list[Pin] = field(default_factory=list)
    how: str = ""
    why: str = ""
    missing: bool = False
    # An LED or another part on the module itself.
    inside: str = ""


class Mapper:
    def __init__(self, c: Circuit, part: Part, family: str, program: Program, board: str | None) -> None:
        self.c, self.part, self.family, self.program = c, part, family, program
        self.text = text_of(part)
        own, chip = table_of(part), line_of(self.text)
        self.stated = line_of(own.chip) if own and own.module else chip
        self.named = board or program.board
        asked = table_named(self.named) if self.named else None
        self.own = own
        self.asked = asked
        self.table = own if own and (own.module or not asked) else asked or own
        self.printed = own if own and own.module else asked if self._lends(asked) else None
        self.chip = self.stated or (line_of(self.printed.chip) if self.printed else "")
        self.index: dict[str, list[Pin]] = {}
        self.blank: list[Pin] = []
        self._fill()

    @property
    def is_module(self) -> bool:
        return self.family in {"arduino", "xiao"} or bool(self.own and self.own.module)

    def _lends(self, asked: Table | None) -> bool:
        """The board that was named says what the names printed on this module are."""
        if not asked or self.own or (self.stated and self.stated != line_of(asked.chip)):
            return False
        said = line_of(self.program.chip) or line_of(self.program.board)
        if said and said != line_of(asked.chip):
            return False
        if "XIAO" in asked.key.upper() or self.family == "xiao":
            return "XIAO" in asked.key.upper() and self.family == "xiao"
        if asked.chip.startswith("ATMEGA") or asked.key == "arduino_nano_nora":
            return self.family == "arduino" and (asked.key != "arduino_nano_nora" or bool(re.search(r"NANO(?![-_ ]?(?:EVERY|33|RP|R4|MATTER))", self.text)))
        return self.family != "arduino"

    def which(self) -> str:
        """The boards that could be named for this module."""
        kind = next((k for k in ("XIAO", "NANO", "FEATHER", "PICO") if k in self.text), "")
        some = [b for b in boards() if kind.lower() in b] if kind else []
        return f"Name the board that is used{', such as ' + ' or '.join(some) if some else ''}"

    def clash(self) -> str:
        """The code is for another chip than the one on the board."""
        said = line_of(self.program.chip) or line_of(self.program.board)
        if not said and self.asked:
            said = line_of(self.asked.chip)
        have = self.stated
        if not said and (m := re.search(r"(?:^|_|32)([fghlwuc]\d[a-z0-9]\d)", self.program.board.lower())) and have.startswith("STM32"):
            said = f"STM32{m[1].upper()}"
        if said and have and said != have:
            return f"The code is built for {said}, but {self.part.ref} is {have} ({self.part.value})."
        return ""

    def _alias(self) -> dict[str, int]:
        key = self.chip.lower().replace("-", "")
        return _data()["esp"].get(key, {})

    def codes(self, name: str) -> list[str]:
        """Every way a program can name this pin, turned into the chip's own name where a table does that."""
        found = list(codes_of(name))
        alias = self._alias()
        for token in _split(name):
            plain = re.sub(r"^([TR]XD)0?$", r"U0\1", token) if alias else token
            if plain in alias:
                found.append(f"GPIO{alias[plain]}")
            found += [t for t in token.split("_") if re.fullmatch(r"[AD]\d{1,2}|P[A-K]\d{2}", t)]
            if self.family == "avr328" and re.fullmatch(r"ADC[67]", token):
                found.append(token)
            if self.printed and token in _LINES and token in self.printed.names and not found:
                found.append(self.printed.names[token])
        out = []
        for code in found:
            if m := re.fullmatch(r"P([A-K])(\d+)", code):
                code = f"P{m[1]}{int(m[2])}"
            out.append(self.turned(code))
        return list(dict.fromkeys(out))

    def turned(self, code: str) -> str:
        """D13 is PB5 on an Uno, and D2 is GPIO4 on a XIAO ESP32C3."""
        if self.printed and re.fullmatch(r"[AD]\d{1,2}", code):
            names_ = self.printed.names
            held = names_.get(code) or (names_.get(code[1:]) if code[0] == "D" else None)
            return held or code
        return code

    def _fill(self) -> None:
        for pin in self.part.pins:
            name = self.c.pin_name(self.part, pin)
            codes = list(dict.fromkeys([*self.codes(pin.name), *(self.codes(name) if name != pin.name else [])]))
            for code in codes:
                self.index.setdefault(code, []).append(pin)
            bare = pin.name.strip()
            if codes or pin.etype in {"power_in", "power_out", "no_connect"} or names.is_power_pin(name) or names.is_ground_pin(name):
                continue
            if not bare or not _SPECIAL.search(bare):
                self.blank.append(pin)

    # From the code to the chip.

    def place(self, p: CodePin) -> Place:
        code, how, why = self._code(p)
        if not code:
            return Place(how=how, why=why)
        pins = self.index.get(code, [])
        if pins:
            return Place(code, pins, how)
        if (inside := self._inside(p, code)) is not None:
            return Place(code, [], how, inside=inside)
        if self.blank:
            some = ", ".join(f"{x.number} ({x.name})" if x.name else x.number for x in self.blank[:4])
            return Place(code, [], how, why=f"no pin of {self.part.ref} is named {code}, and some pins have no name that says what they are: {some}")
        if code.startswith("GPIO") and (some := [k for k in self.index if re.fullmatch(r"[AD]\d{1,2}", k)]):
            return Place(code, [], how, why=f"{self.part.ref} only names its pins {', '.join(some[:3])} and so on, and no table says which of them is {code}. {self.which()}")
        if not self.chip:
            return Place(code, [], how, why=f"which chip is on {self.part.ref} ({self.part.value}) is not known. {self.which()}")
        return Place(code, [], how, missing=True)

    def _inside(self, p: CodePin, code: str) -> str | None:
        if not self.is_module or not self.table:
            return None
        if p.raw == "LED_BUILTIN" or self.table.names.get("LED_BUILTIN") == code:
            return "the LED on the module itself"
        return None

    def _code(self, p: CodePin) -> tuple[str, str, str]:
        raw = re.sub(r"^(?:GPIO_NUM_|GPIO|GP|IO)(?=\d)", "", p.raw)
        gpio = self.chip.startswith(("ESP32", "RP2", "ESP8266")) or bool(self.own and self.own.chip.startswith(("ESP32", "RP2")))
        if p.numbering == "chip" or (p.numbering == "name" and re.fullmatch(r"P\d\.\d+", p.raw)):
            return self._port(p.raw, gpio)
        if p.numbering == "gpio" or (raw != p.raw and raw.isdigit()):
            return self._gpio(raw, gpio)
        if p.numbering == "analog":
            return self._analog(int(raw), gpio)
        if p.numbering == "port":
            return self._sketch_port(p.raw)
        if p.numbering == "name" or not raw.isdigit():
            return self._name(p.raw)
        return self._number(int(raw), gpio)

    def _gpio(self, raw: str, gpio: bool) -> tuple[str, str, str]:
        if gpio and raw.isdigit():
            return f"GPIO{int(raw)}", "GPIO numbers are the chip's own.", ""
        return "", "", f"it is a GPIO number, and {self.part.ref} ({self.part.value}) does not number its pins like that"

    def _port(self, raw: str, gpio: bool) -> tuple[str, str, str]:
        if m := re.fullmatch(r"P([A-K])(\d+)", raw):
            if gpio or self.chip.startswith("NRF"):
                return "", "", f"it is a port of another kind of chip than {self.part.ref} ({self.part.value})"
            return f"P{m[1]}{int(m[2])}", "Port names are the chip's own.", ""
        if m := re.fullmatch(r"P(\d)\.(\d+)", raw):
            port, bit = int(m[1]), int(m[2])
            if self.chip.startswith("NRF") or "NRF5" in self.text:
                return f"P{port}.{bit:02d}", "Port names are the chip's own.", ""
            if self.chip.startswith("ESP32"):
                return f"GPIO{32 * port + bit}", "Zephyr counts 32 pins for each GPIO controller.", ""
            if self.chip.startswith("RP2") and not port:
                return f"GPIO{bit}", "GPIO numbers are the chip's own.", ""
        return "", "", f"what {raw} is on {self.part.ref} ({self.part.value}) is not known"

    def _sketch_port(self, raw: str) -> tuple[str, str, str]:
        m = re.fullmatch(r"P?([A-K])(\d+)", raw)
        if m and self.family == "stm32":
            return f"P{m[1]}{int(m[2])}", "Port names are the chip's own.", ""
        if m and self.program.kind == "arduino" and self.table and self.table.chip.startswith("ATMEGA") and raw.startswith("P"):
            # In the headers of an AVR, PB2 is only the bit number 2.
            code, how, why = self._number(int(m[2]), False)
            return code, f"{raw} is only the number {m[2]} to an Arduino AVR core. {how}" if code else how, why
        return "", "", f"what {raw} is on {self.part.ref} ({self.part.value}) depends on the core"

    def _name(self, raw: str) -> tuple[str, str, str]:
        name = raw.upper()
        table = self.table
        by_table = ""
        if table:
            by_table = table.names.get(name) or (table.names.get(name[1:]) if re.fullmatch(r"D\d+", name) and table.chip.startswith("ATMEGA") else "") or ""
        if by_table:
            return by_table, f"{raw} from {table.source}.", ""
        if self.is_module and self.program.kind != "zephyr":
            hits = [pin for pin in self.part.pins if name in _split(pin.name) or name in {t for x in _split(pin.name) for t in x.split("_")}]
            nets = {self.c.net(self.part, x) for x in hits}
            if hits and len(nets) == 1:
                self.index.setdefault(name, hits)
                return name, f"{self.part.ref} names its own pin {raw}.", ""
        if self.named and not self.asked:
            return "", "", f"no table is stored here for the board {self.named}, so what {raw} means is not known"
        if self.chip.startswith(("ESP32", "RP2", "STM32")):
            return "", "", f"what {raw} means depends on the board that the code is built for. Name that board"
        return "", "", f"no table is stored here that says what {raw} is on {self.part.ref} ({self.part.value})"

    def _analog(self, n: int, gpio: bool) -> tuple[str, str, str]:
        table = self.table
        if table and table.chip.startswith("ATMEGA"):
            # analogRead(4) is A4 to these cores, not pin 4.
            if (held := table.names.get(f"A{n}")) and not (n >= 14 and table.key == "standard"):
                return held, f"analogRead({n}) is A{n} to the AVR core, from {table.source}.", ""
            return self._number(n, gpio)
        if self.chip.startswith("ESP32") and not (table and table.key == "arduino_nano_nora"):
            return self._number(n, gpio)
        return "", "", f"whether analogRead({n}) means a channel or a pin depends on the core"

    def _number(self, n: int, gpio: bool) -> tuple[str, str, str]:
        if self.program.kind not in {"arduino", None}:
            return self._gpio(str(n), gpio)
        table = self.table
        if table and table.chip.startswith("ATMEGA"):
            if held := table.names.get(str(n)):
                return held, f"Arduino numbers from {table.source}.", ""
            return "", "", f"the core has no pin {n}"
        if table and table.key == "arduino_nano_nora":
            if held := table.names.get(f"D{n}") or table.names.get(f"A{n - 17}"):
                return held, f"Arduino numbers from {table.source}.", ""
            return "", "", f"the core has no pin {n}"
        if self.chip.startswith(("ESP32", "ESP8266")) or (table and table.chip.startswith("ESP32")):
            return f"GPIO{n}", "The ESP cores of Arduino use GPIO numbers.", ""
        rp = self.chip.startswith("RP2") or bool(table and table.chip == "RP2040")
        if rp and self.family != "arduino" and "CONNECT" not in self.text:
            if (self.named and not self.asked) or ("XIAO" in self.text and not self.asked):
                return "", "", f"the Arduino cores for this board number the pins in different ways, so {n} is not certain. Name the board"
            return f"GPIO{n}", "The Pico cores of Arduino use GPIO numbers.", ""
        if self.family == "arduino" and self.index.get(f"D{n}"):
            return f"D{n}", f"Arduino pin {n} is the pin that {self.part.ref} names D{n}.", ""
        if self.is_module and not self.chip:
            return "", "", f"{self.part.ref} ({self.part.value}) does not say which chip is on it. {self.which()}"
        return "", "", f"no table is stored here that says which pin of {self.part.ref} ({self.part.value}) the Arduino number {n} is"


# Bus names that some modules print in place of a number.
_LINES = {"SDA", "SCL", "TX", "RX", "SCK", "MOSI", "MISO"}


def oracle(chip: str, table: Table | None):
    """What a program that is compiled for this chip finds defined, or None if that is not certain."""
    line = line_of(chip) or (line_of(table.chip) if table else "")
    yes: set[str] = set()
    if line.startswith("ESP32"):
        short = line.replace("-", "")
        yes = {"ESP32", "ARDUINO_ARCH_ESP32", "ESP_PLATFORM", f"CONFIG_IDF_TARGET_{short}"}
    elif line.startswith("RP2"):
        yes = {"ARDUINO_ARCH_RP2040"}
    elif line.startswith("STM32"):
        yes = {"ARDUINO_ARCH_STM32"}
    elif line.startswith("ATMEGA"):
        yes = {"ARDUINO_ARCH_AVR", "__AVR__"}
        yes |= {"__AVR_ATmega2560__"} if line == "ATMEGA2560" else {"__AVR_ATmega32U4__"} if line == "ATMEGA32U4" else {"__AVR_ATmega328P__"} if line == "ATMEGA328" else set()
    elif line == "ESP8266":
        yes = {"ESP8266", "ARDUINO_ARCH_ESP8266"}
    known = {"ESP32", "ESP8266", "ESP_PLATFORM", "__AVR__", "__AVR_ATmega2560__", "__AVR_ATmega32U4__", "__AVR_ATmega328P__"}

    def says(name: str) -> bool | None:
        if not line:
            return None
        if name in yes:
            return True
        if name in known or name.startswith("ARDUINO_ARCH_"):
            return False
        if name.startswith("CONFIG_IDF_TARGET_") and line.startswith("ESP32"):
            return False
        return None

    return says
