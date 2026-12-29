from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable

from freppy.features.blocks.expand import plain
from freppy.models import Design, Part

GND = re.compile(r"(A|P|D)?GND|VSS|0V", re.IGNORECASE)
WATTS = {"0402": 0.0625, "0603": 0.1, "0805": 0.125, "1206": 0.25, "Axial": 0.25}


class Circuit:
    """Questions about a netlist, by pin name and part value and never by where a part came from."""

    def __init__(self, design: Design) -> None:
        self.design = design
        self.nets: dict[str, list[tuple[Part, str, str]]] = {}
        for part in design.parts:
            for pin in part.pins:
                if pin.net:
                    self.nets.setdefault(pin.net, []).append((part, pin.number, pin.name))

    def parts(self, kind: str) -> list[Part]:
        return [p for p in self.design.parts if re.fullmatch(kind + r"\d+", p.ref)]

    def chip(self, words: str) -> Part | None:
        return next(
            (p for p in self.design.parts
             if re.search(words, f"{p.value} {p.footprint}", re.IGNORECASE)), None,
        )  # fmt: skip

    def net(self, part: Part | None, pin: str) -> set[str]:
        """Nets of the pins with this name; an open pin gives an empty string."""
        found = set()
        for p in part.pins if part else ():
            name = re.sub(r"[~_]\{|\}", "", p.name)
            words = [p.number, name, *name.split("/")]
            if any(re.fullmatch(pin, w, re.IGNORECASE) for w in words):
                found.add(p.net or "")
        return found

    def between(self, kind: str, a: Iterable[str], b: Iterable[str]) -> list[Part]:
        a, b = set(a), set(b)
        found = []
        for part in self.parts(kind):
            ends = [p.net for p in part.pins]
            if len(ends) == 2 and ((ends[0] in a and ends[1] in b) or (ends[1] in a and ends[0] in b)):
                found.append(part)
        return found

    def total(self, kind: str, a, b) -> float:
        return sum(plain(p.value) or 0 for p in self.between(kind, a, b))

    def ohms(self, a, b, low: float, high: float) -> bool:
        return any(low <= (plain(p.value) or 0) <= high for p in self.between("R", a, b))

    @property
    def ground(self) -> set[str]:
        return {n for n in self.nets if GND.fullmatch(n)}

    def on_connector(self, net: Iterable[str]) -> list[Part]:
        return [p for p in self.parts("J") if {x.net for x in p.pins} & set(net)]

    def through(self, net: str) -> set[str]:
        """This net and those one small resistor further, as for USB lines and gate resistors."""
        return {net} | {
            q.net for p in self.parts("R") if (plain(p.value) or 1e9) <= 1100
            for q in p.pins if q.net and net in {x.net for x in p.pins}
        }  # fmt: skip

    def led(self, rail: Iterable[str], volts: float) -> bool:
        """An LED the right way round with 0.5 to 20 mA and a resistor that stays within its power."""
        rail = set(rail)
        for led in self.parts("D"):
            a = next(iter(self.net(led, "A")), "")
            k = next(iter(self.net(led, "K")), "")
            for r in self.parts("R"):
                ends = {p.net for p in r.pins}
                ohms = plain(r.value) or 0
                high = (ends & rail and a in ends and k in self.ground)
                low = (a in rail and k in ends and ends & self.ground)
                if ohms and (high or low):
                    amps = (volts - 2.0) / ohms
                    size = next((w for s, w in WATTS.items() if s in r.footprint), 0.1)
                    if 0.0005 <= amps <= 0.02 and amps**2 * ohms <= size:
                        return True
        return False


def size(d: Design) -> tuple[float, float]:
    points = [p for loop in d.board.outline for p in loop]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return max(xs) - min(xs), max(ys) - min(ys)


def within(d: Design, a: float, b: float) -> bool:
    small, large = sorted(size(d))
    return small <= min(a, b) + 0.05 and large <= max(a, b) + 0.05


def near_edge(d: Design, part: Part, most: float) -> bool:
    x0, y0 = (min(p[k] for loop in d.board.outline for p in loop) for k in (0, 1))
    x1, y1 = (max(p[k] for loop in d.board.outline for p in loop) for k in (0, 1))
    pads = [p for p in d.board.pads if p.ref == part.ref]
    return any(
        min(abs(p.x - x0), abs(p.x - x1), abs(p.y - y0), abs(p.y - y1)) <= most for p in pads
    )


def buttons(c: Circuit) -> dict[str, bool]:
    header = next((p for p in c.parts("J") if len(p.pins) == 4), None)
    nets = {p.net for p in header.pins} if header else set()
    lines = {
        n for s in c.parts("SW") for n in {p.net for p in s.pins if p.net} - c.ground
        if {p.net for p in s.pins} & c.ground
    }  # fmt: skip
    supply = nets - lines - c.ground
    return {
        "two switches and one 4 pin 2.54 mm header": len(c.parts("SW")) == 2
        and bool(header) and "2.54" in header.footprint,
        "header carries supply, ground and both lines": len(nets) == 4 and len(lines & nets) == 2
        and bool(nets & c.ground),
        "each line has a pull-up of 1k to 100k": len(lines) == 2
        and all(c.ohms({n}, supply, 1e3, 1e5) for n in lines),
        "at most 35 x 25 mm": within(c.design, 35, 25),
    }  # fmt: skip


def power12(c: Circuit) -> dict[str, bool]:
    ends = c.parts("J")
    first = {(p.pins[0].net, p.pins[1].net) for p in ends if len(p.pins) == 2}
    pair = next(iter(first), ("", ""))
    rail = set(pair) - c.ground
    return {
        "four terminals with 5 mm pitch": len(ends) == 4
        and all(re.search(r"P5\.0[08]?", p.footprint) for p in ends),
        "all in parallel with the same order": len(first) == 1 and bool(set(pair) & c.ground),
        "LED the right way with a fitting resistor": c.led(rail, 12),
        "terminals at the edges": all(near_edge(c.design, p, 12) for p in ends),
    }


def clock(c: Circuit) -> dict[str, bool]:
    u, bt = c.chip("DS3231"), next(iter(c.parts("BT")), None)
    v, sda, scl = c.net(u, "VCC"), c.net(u, "SDA"), c.net(u, "SCL")
    sqw = c.net(u, r"INT.*|SQW.*")
    header = next((p for p in c.parts("J") if {x.net for x in p.pins} & sda), None)
    nets = {p.net for p in header.pins} if header else set()
    rst = next(iter(c.net(u, "RST")), "")
    joined = [p for p, _, _ in c.nets.get(rst, []) if p.ref != u.ref] if rst else []
    battery = c.net(u, "VBAT")
    return {
        "every ground pin of the clock on ground": bool(u) and c.net(u, "GND|N\\.?C\\.?") <= c.ground,
        "coin cell on VBAT, its other end on ground": bool(bt) and c.net(bt, r"\+") == battery
        and c.net(bt, "-") <= c.ground and bool(c.net(bt, "-")),
        "nothing can charge the cell": not c.between("[RD]", battery, v) and battery != v,
        "header has supply, ground, SDA, SCL and the square wave": all(
            nets & x for x in (v, sda, scl, sqw, c.ground)),
        "pull-ups on SDA, SCL and the square wave": all(
            c.ohms(x, v, 1e3, 1e5) for x in (sda, scl, sqw)),
        "100 nF at the supply": c.total("C", v, c.ground) >= 90e-9,
        "RST open or with a capacitor": all(p.ref[0] == "C" for p in joined),
    }  # fmt: skip


def motors(c: Circuit) -> dict[str, bool]:
    u = c.chip("DRV8833")
    vm, vcp, g = c.net(u, "VM"), c.net(u, "VCP"), c.ground
    outs = [c.net(u, a) | c.net(u, b) for a, b in (("AOUT1", "AOUT2"), ("BOUT1", "BOUT2"))]
    ends = [{p.net for p in j.pins} for j in c.parts("J") if len(j.pins) == 2]
    header = next((p for p in c.parts("J") if {x.net for x in p.pins} & c.net(u, "AIN1")), None)
    nets = {p.net for p in header.pins} if header else set()
    sleep = c.net(u, "n?SLEEP")
    sense = [
        bool(n) and (n <= g or c.ohms(n, g, 0.05, 0.2)) for n in (c.net(u, "AISEN"), c.net(u, "BISEN"))
    ]
    return {
        "each motor on its own terminal": bool(u) and all(o in ends for o in outs),
        "battery on a terminal with ground": any(vm <= e and e & g for e in ends if vm),
        "10 uF or more at VM": c.total("C", vm, g) >= 9.9e-6,
        "2.2 uF at VINT": 2e-6 <= c.total("C", c.net(u, "VINT"), g) <= 1.1e-5,
        "10 nF from VCP to VM": 9e-9 <= c.total("C", vcp, vm) <= 1.1e-7,
        "sense pins allow 1 A": all(sense),
        "sleep pin is high or driven": "" not in sleep and (
            bool(sleep & nets) or any(c.between("R", sleep, set(c.nets) - g))),
        "header has the four inputs and ground": bool(nets & g) and all(
            c.net(u, n) <= nets for n in ("AIN1", "AIN2", "BIN1", "BIN2")),
        "every ground pad on ground": c.net(u, "GND|EP|PPAD|PAD") <= g,
        "at most 50 x 40 mm": within(c.design, 50, 40),
    }  # fmt: skip


def usb_c(c: Circuit) -> dict[str, bool]:
    j = next((p for p in c.design.parts if "USB_C" in p.footprint), None)
    one, two, g = c.net(j, "CC1") - {""}, c.net(j, "CC2") - {""}, c.ground
    return {
        "CC1 and CC2 each with their own 5.1k": bool(one) and bool(two) and one != two
        and c.ohms(one, g, 5e3, 5.2e3) and c.ohms(two, g, 5e3, 5.2e3),
        "all supply and ground contacts joined": bool(j) and len(c.net(j, "VBUS")) == 1
        and c.net(j, "GND") <= g,
    }  # fmt: skip


REGULATORS = {
    # Name: least input and output capacitance, dropout in V at the load, most output current.
    r"AP2112": (0.9e-6, 0.9e-6, 0.25, 0.6),
    r"AP7361C": (0.9e-6, 2.1e-6, 0.36, 1.0),
    r"MCP1700": (0.9e-6, 0.9e-6, 0.178, 0.25),
    r"MCP1825": (0.9e-6, 0.9e-6, 0.21, 0.5),
    r"MCP1826": (0.9e-6, 0.9e-6, 0.25, 1.0),
    r"TLV757|TLV755": (0.9e-6, 0.9e-6, 0.3, 1.0),
    r"AP2114": (4.6e-6, 4.6e-6, 0.75, 1.0),
    r"AP2127": (0.9e-6, 0.9e-6, 0.3, 0.3),
    r"XC6220": (0.9e-6, 0.9e-6, 0.2, 1.0),
    r"LP5907": (0.9e-6, 0.9e-6, 0.12, 0.25),
    r"LD1117|AMS1117|LM1117|AZ1117|NCP1117": (0.9e-6, 9.9e-6, 1.1, 0.8),
}


def regulator(c: Circuit, amps: float, lowest: float) -> dict[str, bool]:
    """A linear 3.3 V regulator; one the table does not know must be read by a person."""
    u, known = next(
        ((p, v) for w, v in REGULATORS.items() if (p := c.chip(w))), (None, (0, 0, 9, 0))
    )
    vin, vout = c.net(u, "VIN|VI|IN"), c.net(u, "VOUT|VO|OUT")
    enable = c.net(u, "EN|SHDN|CE")
    return {
        "regulator is one the checklist knows": u is not None,
        "regulator gives the current at the lowest input": known[3] >= amps
        and lowest - known[2] >= 3.3 * 0.97,
        "regulator has the capacitors its sheet asks": c.total("C", vin, c.ground) >= known[0]
        and c.total("C", vout, c.ground) >= known[1],
        "enable pin does not float": "" not in enable and not enable & c.ground,
    }  # fmt: skip


def lipo(c: Circuit) -> dict[str, bool]:
    u, g = c.chip("MCP73831"), c.ground
    vdd, vbat, stat = c.net(u, "VDD"), c.net(u, "VBAT"), c.net(u, "STAT")
    battery = next((p for p in c.parts("(J|BT)") if "JST_PH" in p.footprint), None)
    cell = {p.net for p in battery.pins} - g if battery else set()
    switch = next(iter(c.parts("SW")), None)
    load = {n for p in c.parts("J") if len(p.pins) == 2 and p is not battery
            for n in {x.net for x in p.pins} - g}  # fmt: skip
    regulated = next((p for w in REGULATORS if (p := c.chip(w))), None)
    vin = c.net(regulated, "VIN|VI|IN")
    lit = any(
        c.between("D", {x}, vdd) and c.between("R", {x}, stat)
        or c.between("D", {x}, stat) and c.between("R", {x}, vdd)
        for x in c.nets
    )
    right = any(
        next(iter(c.net(d, "A")), "") in vdd or c.between("R", c.net(d, "A"), vdd)
        for d in c.parts("D")
    )
    return usb_c(c) | {
        "charger set to 500 mA": c.ohms(c.net(u, "PROG"), g, 1.9e3, 2.1e3),
        "4.7 uF at both ends of the charger": c.total("C", vdd, g) >= 4.6e-6
        and c.total("C", vbat, g) >= 4.6e-6,
        "charge LED from VDD into STAT": lit and right,
        "battery on the charger output and not behind the switch": bool(vbat) and cell == vbat,
        "switch cuts the load": bool(switch) and not vin & vbat and bool(
            {p.net for p in switch.pins} & (vbat | vin)),
        "3.3 V on a 2 pin header": bool(load & c.net(regulated, "VOUT|VO|OUT")),
    } | regulator(c, 0.3, 3.7) | {"at most 50 x 30 mm": within(c.design, 50, 30)}  # fmt: skip


def logger(c: Circuit) -> dict[str, bool]:
    u, g = c.chip("ATmega328"), c.ground
    v = c.net(u, "VCC")
    pins = {n: c.net(u, rf"{n}|.*/{n}|{n}/.*") for n in
            ("PB3", "PB4", "PB5", "PD0", "PD1", "PC0", "PC1", "PC2", "PC3", "PB6", "PB7", "PC6")}
    card = next((p for p in c.parts("J") if re.search("sd", p.footprint, re.IGNORECASE)), None)
    isp = next((p for p in c.parts("J") if "02x03" in p.footprint or "2x03" in p.footprint), None)
    order = [next(iter(c.net(isp, str(n))), None) for n in range(1, 7)] if isp else []
    want = [pins["PB4"], v, pins["PB5"], pins["PB3"], pins["PC6"], g]
    serial = next((p for p in c.parts("J") if len(p.pins) == 6 and p is not isp
                   and {x.net for x in p.pins} & pins["PD1"]), None)
    said = [next(iter(c.net(serial, str(n))), None) for n in range(1, 7)] if serial else []
    said = said if said and said[0] in g else said[::-1]
    supply = c.net(next((p for w in REGULATORS if (p := c.chip(w))), None), "VOUT|VO|OUT")
    reset = pins["PC6"]
    analog = next((p for p in c.parts("J") if {x.net for x in p.pins} & pins["PC0"]), None)
    ports = {p.net for p in analog.pins} if analog else set()
    crystal = pins["PB6"], pins["PB7"]
    cs = c.net(card, "DAT3.*|CD/DAT3|CS")
    small = [p for p in c.between("C", v, g) if 9e-8 <= (plain(p.value) or 0) <= 1.1e-7]
    free = [n for p in u.pins if re.match(r"P[BCD]\d", p.name) and (n := p.net)] if u else []
    return {
        "every supply and ground pin joined": bool(u) and len(v) == 1 and c.net(u, "AVCC") <= v
        and c.net(u, "GND") <= g and v == supply,
        "100 nF at each supply pin": len(small) >= 3,
        "AREF has only a capacitor": bool(c.between("C", c.net(u, "AREF"), g))
        and not c.net(u, "AREF") & v,
        "8 MHz crystal with load capacitors": any(
            "8" in y.value and all(x & {p.net for p in y.pins} for x in crystal)
            for y in c.parts("(Y|X)")) and all(1e-11 <= c.total("C", x, g) <= 4e-11 for x in crystal),
        "reset pulled up, and DTR through 100 nF": c.ohms(reset, v, 1e3, 1e5) and bool(said)
        and 9e-8 <= c.total("C", reset, {said[5]}) <= 1.1e-7,
        "programming header in the standard order": bool(order)
        and all(o in w for o, w in zip(order, want, strict=True)),
        "serial header in the standard order": bool(said) and said[0] in g
        and bool(c.through(said[3]) & pins["PD1"] or c.through(said[3]) & pins["PD0"])
        and bool(c.through(said[4]) & (pins["PD0"] | pins["PD1"])) and said[2] not in supply,
        "card wired for SPI with supply and pull-up": c.net(card, "CMD|DI|MOSI") <= pins["PB3"]
        and c.net(card, "DAT0|DO|MISO") <= pins["PB4"] and c.net(card, "CLK|SCLK|SCK") <= pins["PB5"]
        and c.net(card, "VDD|VCC") <= supply and c.net(card, "VSS|GND") <= g
        and c.ohms(cs, supply, 1e3, 1.1e5) and bool(cs & set(free)),
        "A0 to A3 with supply and ground": all(pins[f"PC{n}"] & ports for n in range(4))
        and bool(ports & supply) and bool(ports & g),
        "status LED on a free pin": any(c.led(c.through(n) | {n}, 3.3) for n in set(free)),
    } | regulator(c, 0.25, 4.75)  # fmt: skip


def usb_data(c: Circuit, chip: Part | None, plus: str, minus: str, ohms: bool) -> bool:
    j = next((p for p in c.design.parts if "USB_C" in p.footprint), None)
    for name, pin in (("D\\+", plus), ("D-", minus)):
        near, far = c.net(j, name) - {""}, c.net(chip, pin) - {""}
        if len(near) != 1 or len(far) != 1:
            return False
        if ohms and not c.ohms(near, far, 20, 34):
            return False
        if not ohms and near != far and not c.ohms(near, far, 0, 34):
            return False
    return True


def pico(c: Circuit) -> dict[str, bool]:
    u, g = c.chip("^RP2040"), c.ground
    v = c.net(u, "IOVDD")
    flash = next((p for p in c.parts("U") if re.search("25Q|W25|GD25|AT25", p.value)), None)
    pairs = (("QSPI_SS", "CS"), ("QSPI_SCLK", "CLK|SCLK"), ("QSPI_SD0", "DI.*|IO0|SI.*"),
             ("QSPI_SD1", "DO.*|IO1|SO.*"), ("QSPI_SD2", ".*IO2.*|.*WP.*"),
             ("QSPI_SD3", ".*IO3.*|.*HOLD.*"))  # fmt: skip
    core = c.net(u, "VREG_VOUT")
    ios = {n for k in range(30) for n in c.net(u, f"GPIO{k}") if n}
    rows = [p for p in c.parts("J") if len({x.net for x in p.pins} & ios) >= 5]
    nets = {x.net for p in rows for x in p.pins}
    select = {n for x in c.net(u, "QSPI_SS") for n in c.through(x)}
    small = [p for p in c.between("C", v, g) if 9e-8 <= (plain(p.value) or 0) <= 1.1e-7]
    return usb_c(c) | {
        "USB data through 27 ohm each": usb_data(c, u, "USB_DP", "USB_DM", True),
        "flash on the six flash pins": bool(flash) and all(
            c.net(u, a) and c.net(u, a) == c.net(flash, b) for a, b in pairs),
        "12 MHz crystal with load capacitors": any("12" in y.value for y in c.parts("(Y|X)"))
        and bool(c.total("C", c.net(u, "XIN"), g)),
        "core supply joined with 1 uF": core == c.net(u, "DVDD") and "" not in core
        and c.total("C", core, g) >= 0.99e-6,
        "supply pins joined and 6 or more 100 nF": len(v) == 1 and c.net(u, "USB_VDD") == v
        and c.net(u, "ADC_AVDD") <= v and c.net(u, "VREG_VIN") == v and len(small) >= 6,
        "boot button pulls the flash select low": button(c, select),
        "reset button pulls RUN low": button(c, c.net(u, "RUN")),
        "TESTEN on ground": bool(c.net(u, "TESTEN")) and c.net(u, "TESTEN") <= g,
        "two rows with at least 20 GPIO, supply and ground": len(rows) == 2
        and len(nets & ios) >= 20 and bool(nets & v) and bool(nets & g),
        "the rows sit at opposite sides": len(rows) == 2 and opposite(c.design, *rows),
    } | regulator(c, 0.2, 4.4)  # fmt: skip


def button(c: Circuit, nets: set[str]) -> bool:
    return any(
        {p.net for p in s.pins} & (nets - {""}) and {p.net for p in s.pins} & c.ground
        for s in c.parts("SW")
    )


def opposite(d: Design, one: Part, two: Part) -> bool:
    """Both rows run the same way, and each is nearer to its own board side than to the middle."""
    loop = [p for path in d.board.outline for p in path]
    spots = [[(p.x, p.y) for p in d.board.pads if p.ref == part.ref] for part in (one, two)]
    for k in (0, 1):
        low, high = min(p[k] for p in loop), max(p[k] for p in loop)
        spread = [max(s[k] for s in x) - min(s[k] for s in x) for x in spots]
        mid = sorted((sum(s[k] for s in x) / len(x) - low) / (high - low) for x in spots)
        if max(spread) <= 3 and mid[0] <= 0.25 and mid[1] >= 0.75:
            return True
    return False


def wireless(c: Circuit) -> dict[str, bool]:
    u, g = c.chip("ESP32-S3"), c.ground
    v, en = c.net(u, "3V3"), c.net(u, "EN|CHIP_PU")
    ios = {n for k in range(49) for n in c.net(u, f"IO{k}|GPIO{k}") if n}
    pulled = {n for n in ios if c.ohms({n}, v, 1e3, 1e5)}
    plugs = [{x.net for x in p.pins} for p in c.parts("J") if "USB_C" not in p.footprint]
    boot = c.net(u, "IO0|GPIO0")
    strap = {n for k in (45, 46) for n in c.net(u, f"IO{k}|GPIO{k}") if n}
    serial = c.net(u, "TXD0|U0TXD"), c.net(u, "RXD0|U0RXD")
    return usb_c(c) | {
        "can be programmed over USB or a serial plug": usb_data(c, u, "USB_D\\+", "USB_D-", False)
        or any(all(x - {""} & p for x in serial) for p in plugs),
        "10 uF or more and 100 nF at the module": c.total("C", v, g) >= 1e-5
        and any((plain(p.value) or 1) <= 1.1e-7 for p in c.between("C", v, g)),
        "EN with pull-up and capacitor": c.ohms(en, v, 1e3, 1e5) and c.total("C", en, g) >= 9e-8,
        "a way to start the loader by hand": button(c, boot)
        or any(p & (boot - {""}) and p & g for p in plugs),
        "plug has 3.3 V, ground and two pulled-up lines": any(
            p & v and p & g and len(p & pulled) >= 2 for p in plugs),
        "status LED on a pin of the module": any(c.led(c.through(n), 3.3) for n in ios),
        "nothing pulls IO45 or IO46 up": not c.between("R", strap, v),
        "every ground pad on ground": c.net(u, "GND") <= g,
    } | regulator(c, 0.5, 4.4)  # fmt: skip


BUCKS = {
    # Name: most input in V, the same for a moment, most output in A, reference in V or 0 if
    # fixed, and whether it needs a diode of its own.
    r"AP63205|AP63203": (32, 35, 2, 0, False),
    r"AP63200": (32, 35, 2, 0.8, False),
    r"LM2596|LM2576": (40, 45, 3, 1.23, True),
    r"TPS5430": (36, 38, 3, 1.221, True),
    r"TPS54331": (28, 30, 3, 0.8, True),
    r"TPS54202": (28, 30, 2, 0.596, False),
    r"TPS54302|TPS54308": (28, 30, 3, 0.596, False),
    r"MP1584": (28, 30, 3, 0.8, True),
    r"LMR14020": (40, 45, 2, 0.75, True),
    r"LMR14030": (40, 45, 3, 0.75, True),
    r"MP2307|MP2315": (23, 26, 3, 0.8, False),
    r"LM2675|LM2674": (40, 45, 1, 1.21, True),
}
SWITCH = "SW|PH|OUT|LX|VSW|SWITCH"


def switcher(c: Circuit, highest: float, amps: float, out: float) -> dict[str, bool]:
    none = (0, 0, 0, 0, False)
    u, known = next(((p, v) for w, v in BUCKS.items() if (p := c.chip(w))), (None, none))
    most, _, gives, reference, diode = known
    g, vin, node = c.ground, c.net(u, "VIN|IN|PVIN"), c.net(u, SWITCH)
    coil = next((p for p in c.parts("L") if {x.net for x in p.pins} & node), None)
    vout = {p.net for p in coil.pins} - node if coil else set()
    feedback = c.net(u, "FB|VSENSE|VFB|FEEDBACK")
    exact = feedback == vout
    if reference and not exact:
        top, low = c.between("R", feedback, vout), c.between("R", feedback, g)
        exact = bool(top and low) and abs(
            reference * (1 + plain(top[0].value) / plain(low[0].value)) / out - 1) < 0.04
    boot = c.net(u, "BST|BOOT|CB|BS") - {""}
    return {
        "converter is one the checklist knows": u is not None,
        "converter takes the input": most >= highest,
        "converter gives the current": gives >= amps,
        "output voltage is right": exact and bool(vout),
        "input and output capacitors": c.total("C", vin, g) >= 4.6e-6
        and c.total("C", vout, g) >= 2e-5,
        "bootstrap capacitor to the switch node": not boot or bool(c.between("C", boot, node)),
        "coil value is usual": bool(coil) and 1e-6 <= (plain(coil.value) or 0) <= 1.5e-4,
        "diode at the switch node if the chip needs one": not diode or any(
            c.net(d, "K") <= node and c.net(d, "A") <= g for d in c.parts("D") if c.net(d, "K")),
        "enable pin is not on ground": not c.net(u, "EN|ENA") & g,
    }  # fmt: skip


def cabinet(c: Circuit) -> dict[str, bool]:
    ends = [{p.net for p in j.pins} for j in c.parts("J") if len(j.pins) == 2]
    node = {n for w in BUCKS for n in c.net(c.chip(w), SWITCH)}
    coil = {x.net for p in c.parts("L") for x in p.pins} - node
    return {
        "a screw terminal for each side, with ground": len(ends) >= 2
        and sum(bool(e & c.ground) for e in ends) >= 2
        and all("Terminal" in p.footprint for p in c.parts("J")),
        "the output terminal is on the 5 V": any(e & coil and e & c.ground for e in ends),
    } | switcher(c, 24 * 1.1, 2.0, 5.0)  # fmt: skip


HIGH = {
    # Linear regulators for a higher input: most input in V, the same for a moment.
    r"AMS1117|LM1117|LD1117|AZ1117|NCP1117": (15, 15),
    r"MCP1703": (16, 18),
    r"MCP1702": (13.2, 14.5),
    r"AP2204": (24, 24),
    r"HT75": (24, 24),
    r"LM2936": (40, 60),
    r"78L33": (30, 30),
    r"LP2951|LP2950": (30, 30),
    r"LM317": (40, 40),
}
SURGE = re.compile(r"SM[ABCF]J?(\d+)|SMBJ(\d+)|1\.5KE(\d+)|P6KE(\d+)|P6SMB(\d+)", re.IGNORECASE)


def car(c: Circuit) -> dict[str, bool]:
    g = c.ground
    plugs = [{x.net for x in p.pins} for p in c.parts("J")]
    linear = next(((p, v) for w, v in HIGH.items() if (p := c.chip(w))), None)
    if linear:
        u, (most, moment) = linear
        vin, rail = c.net(u, "VIN|VI|IN"), c.net(u, "VOUT|VO|OUT")
        power = {
            "regulator takes the 14.4 V of a running engine": most >= 14.4,
            "regulator has input and output capacitors": c.total("C", vin, g) >= 9e-8
            and c.total("C", rail, g) >= 9e-7,
            "regulator gives 3.3 V": bool(re.search(r"3\.?3|33", u.value)),
        }
    else:
        u = next((p for w in BUCKS if (p := c.chip(w))), None)
        moment = next((v[1] for w, v in BUCKS.items() if c.chip(w)), 0)
        node = c.net(u, SWITCH)
        rail = {n for p in c.parts("L") for x in p.pins if (n := x.net) not in node}
        power = switcher(c, 14.4, 0.05, 3.3)
    lines = {n for n in c.nets if c.ohms({n}, rail, 1e3, 1e5)}
    plug = next((p for p in plugs if len(p) == 4 and p & rail and p & g), set())
    bus = plug & lines
    ends = {n: {p.ref for p, _, _ in c.nets[n] if p.ref[0] in "JU"} for n in bus}
    clamps = [
        float(next(x for x in m.groups() if x)) * 1.62 for d in c.parts("D")
        if (m := SURGE.search(d.value)) and {p.net for p in d.pins} & g
    ]  # fmt: skip
    feeds = {n for p in plugs if p != plug for n in p - g - {None}}
    return power | {
        "12 V input with ground on a connector": any(p & g and p - g for p in plugs if p != plug),
        "four-pin plug with 3.3 V, ground and two pulled-up lines": len(bus) == 2,
        "both lines go on to a controller or a connector": bool(ends)
        and all(len(e) >= 2 for e in ends.values()),
        "LED shows that it is on": c.led(rail, 3.3) or c.led(feeds, 14.4),
        "surges of a car stay below what the regulator takes": moment >= 40
        or any(x <= moment for x in clamps),
    }  # fmt: skip


# Currents that follow from the description, so that both arms are judged by the same numbers.
AMPS: dict[str, Callable[[Circuit], dict[str, float]]] = {
    "power12": lambda c: _on(c.parts("J")[0].pins, c, 3.0),
    "motors": lambda c: {
        n: a for pin, a in (("VM", 2.0), ("[AB]OUT[12]", 1.0))
        for n in c.net(c.chip("DRV8833"), pin) if n
    },
    "lipo": lambda c: {n: 0.5 for n in c.net(c.chip("MCP73831"), "VDD|VBAT") if n},
    "cabinet": lambda c: {n: 2.0 for p in c.parts("L") for x in p.pins if (n := x.net)},
    "wireless": lambda c: {n: 0.5 for n in c.net(c.chip("ESP32-S3"), "3V3") if n},
}
CHECKS = {
    f.__name__: f
    for f in (buttons, power12, clock, motors, lipo, logger, pico, wireless, cabinet, car)
}


def _on(pins, c: Circuit, amps: float) -> dict[str, float]:
    return {p.net: amps for p in pins if p.net and p.net not in c.ground}


def checked(name: str, design: Design) -> dict[str, bool]:
    circuit = Circuit(design)
    found = {}
    for words, right in CHECKS[name](circuit).items():
        found[words] = bool(right)
    return found


def needed(name: str, design: Design) -> dict[str, float]:
    if name not in AMPS:
        return {}
    try:
        return {n: a for n, a in AMPS[name](Circuit(design)).items() if math.isfinite(a)}
    except (IndexError, AttributeError):
        return {}
