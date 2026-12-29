from __future__ import annotations

import re

_GROUND = re.compile(r"[ADPSC]?GND[ADPS\d]?|GNDREF|GNDPWR|GNDISO|ISOGND|VSS[AD]?|0V|EARTH|GROUND")
_GROUND_WORDS = {
    "PWR", "POWER", "ANA", "ANALOG", "DIG", "DIGITAL", "USB", "MCU", "SYS", "BAT", "BATT", "MOTOR",
    "CHASSIS", "SHIELD", "SIG", "SIGNAL", "MAIN", "ISO", "COMMON", "A", "D", "P", "RF",
}  # fmt: skip
_SUPPLY_WORDS = {
    "VCC", "VDD", "VBUS", "VIN", "VBAT", "VBATT", "BATT", "BAT", "AVDD", "DVDD", "VDDA", "VDDD",
    "VCCA", "VCCD", "AVCC", "DVCC", "VDDIO", "VCCIO", "IOVDD", "VSYS", "USB", "SYS", "MCU", "IO",
    "ANALOG", "DIGITAL", "ANA", "DIG", "PWR", "POWER", "RAIL", "SUPPLY", "MAIN", "AUX", "CORE",
    "A", "D", "P", "VEE", "PERIPH", "ALWAYS", "STBY", "RF", "SENSOR", "SENSORS", "LDO", "ISO",
}  # fmt: skip
_SUPPLY_ANCHOR = {
    "VCC", "VDD", "VBUS", "VIN", "VBAT", "VBATT", "BATT", "AVDD", "DVDD", "VDDA", "VDDD", "VCCA",
    "VCCD", "AVCC", "DVCC", "VDDIO", "VCCIO", "IOVDD", "VSYS", "VEE", "BAT",
}  # fmt: skip
_VOLTAGE = re.compile(
    r"(?P<sign>[+-]?)(?P<prefix>P|V|VCC|VDD|AVDD|DVDD|VDDIO|VCCIO)?"
    r"(?:(?P<whole>\d+)V(?P<frac>\d{1,2})?|(?P<dec>\d+[.P]\d+)V)(?P<tail>[ADP]?)"
)
_POWER_PIN = re.compile(
    r"(?:[AD]?V(?:DD|CC)(?:A|D|IO|Q|INT|EXT|_?\d+)?|IOVDD|VIN\d?|PVIN|AVIN|VM|VS|V\+|VDD_?\w{1,4})"
)
_GROUND_PIN = re.compile(r"(?:[ADP]?GND[ADP]?_?\d*|[AD]?VSS[AD]?_?\d*|EP_?GND|GND_?EP)")


_WRAPPED = re.compile(r"<([^<>]+)>|\[([^\[\]]+)\]|\{([^{}]+)\}|\(([^()]+)\)|\"([^\"]+)\"|'([^']+)'")
# A member of a bus group, PWR.GND, but not the point in VCC_3.3V.
_GROUP = re.compile(r"[A-Z]\w*(?:(?<!\d)\.|\.(?!\d))")
_COUNT = re.compile(r"\d{1,2}")


def unwrap(net: str) -> str:
    """The name without the brackets or quotes that some tools put around it."""
    net = net.strip()
    while match := _WRAPPED.fullmatch(net):
        net = match[match.lastindex].strip()
    return net


def leaf(net: str) -> str:
    return unwrap(unwrap(net).rsplit("/", 1)[-1].replace("{slash}", "/"))


def unnumbered(name: str) -> str:
    """VBUS_1 is a second VBUS."""
    return re.sub(r"(?<=[A-Za-z])_\d{1,2}$", "", name)


def is_auto(net: str) -> bool:
    return bool(re.match(r"(?:Net-\(|unconnected-\(|no_connect|N\$|unnamed)", unwrap(net)))


def is_unconnected(net: str | None) -> bool:
    return not net or unwrap(net).startswith(("unconnected-(", "no_connect"))


def _rail(net: str) -> str:
    name = leaf(net).upper()
    match = _GROUP.match(name)
    return name[match.end() :] if match else name


def is_ground(net: str | None) -> bool:
    if not net or is_auto(net):
        return False
    # The ground node of SPICE.
    if unwrap(net) == "0":
        return True
    found = [t for t in re.split(r"[_\-\s.]", _rail(net)) if t]
    grounds = [i for i, t in enumerate(found) if _GROUND.fullmatch(t)]
    return bool(grounds) and all(
        i in grounds or t in _GROUND_WORDS or (i > grounds[0] and _COUNT.fullmatch(t))
        for i, t in enumerate(found)
    )


def supply(net: str | None) -> tuple[bool, float | None]:
    """Whether the name is a supply rail, and its voltage when the name states exactly one."""
    if not net or is_auto(net) or is_ground(net):
        return False, None
    # VIN+ is left alone: it is usually a sense input.
    name = re.sub(r"\b(V?BATT?)\+$", r"\1", _rail(net))
    # tscircuit style, since "." is not allowed in its net names: V3_3, V5.
    if match := re.fullmatch(r"V(\d+)_(\d)|V(5|12|24)", name):
        return True, float(match[3] or f"{match[1]}.{match[2]}")
    volts: set[float] = set()
    anchored = False
    found = [t for t in re.split(r"[_\s:]|(?<=\w)-(?=\w)", name) if t]
    # +5V_2 is a second 5 V rail, but VIN_2 is usually a measured channel.
    if len(found) > 1 and _COUNT.fullmatch(found[-1]) and found[-2] != "VIN":
        found.pop()
    for token in found:
        if match := _VOLTAGE.fullmatch(token):
            text = match["dec"] or f"{match['whole']}.{match['frac'] or 0}"
            value = float(text.replace("P", "."))
            volts.add(-value if match["sign"] == "-" else value)
            anchored = True
        elif token.lstrip("+") in _SUPPLY_WORDS:
            anchored |= token.lstrip("+") in _SUPPLY_ANCHOR or token.startswith("+")
        else:
            return False, None
    if not anchored:
        return False, None
    return True, volts.pop() if len(volts) == 1 else None


def tokens(name: str) -> set[str]:
    """Alternative functions in a pin name: "PB7/I2C1_SDA" gives {"PB7", "I2C1_SDA"}."""
    text = re.sub(r"~\{([^}]*)\}", r"\1", name.replace("{slash}", "/")).upper()
    # PDF text can put a stray space beside an underscore: "CRS_ SYNC".
    text = re.sub(r"\s*_\s*", "_", text)
    return {part for part in re.split(r"[/\s,()|]+", text) if part and part != "~"}


def is_power_pin(name: str) -> bool:
    found = tokens(name)
    return bool(found) and all(_POWER_PIN.fullmatch(token) for token in found)


def is_ground_pin(name: str) -> bool:
    found = tokens(name)
    return bool(found) and all(_GROUND_PIN.fullmatch(token) for token in found)
