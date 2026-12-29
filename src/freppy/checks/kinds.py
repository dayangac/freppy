from __future__ import annotations

import re

from ..models import Part
from . import names, values

_REF = {
    "R": "R", "C": "C", "L": "L", "FB": "FB", "D": "D", "LED": "D", "Q": "Q", "U": "U", "IC": "U",
    "J": "J", "P": "J", "CN": "J", "CON": "J", "X": "X", "Y": "X", "F": "F", "RN": "RN", "TP": "TP",
    "H": "H", "JP": "JP", "SW": "SW", "BT": "BT",
}  # fmt: skip
_WORDS = {
    "RES": "R", "CAP": "C", "IND": "L", "DIODE": "D", "FET": "Q", "MOSFET": "Q", "BJT": "Q",
    "MCU": "U", "CPU": "U", "CONN": "J", "XTAL": "X", "FUSE": "F", "BAT": "BT",
}  # fmt: skip
_LIB = [
    (re.compile(r"Device:R(?:_Small|_US|_Small_US)?$|resistor$", re.IGNORECASE), "R"),
    (re.compile(r"Device:C(?:_|$)|capacitor$", re.IGNORECASE), "C"),
    (re.compile(r"Device:(?:L_)?Ferrite", re.IGNORECASE), "FB"),
    (re.compile(r"Device:L(?:_|$)|inductor$", re.IGNORECASE), "L"),
    (
        re.compile(r"Device:(?:LED|D)(?:_|$)|^Diode:|^LED:|(?:_|^)(?:led|diode)$", re.IGNORECASE),
        "D",
    ),
    (re.compile(r"Device:(?:Poly)?fuse|fuse$", re.IGNORECASE), "F"),
    (re.compile(r"Device:(?:Crystal|Resonator)|crystal$", re.IGNORECASE), "X"),
    (re.compile(r"TestPoint", re.IGNORECASE), "TP"),
    (re.compile(r"^simple_(?:mosfet|transistor)$"), "Q"),
    (re.compile(r"^simple_(?:pin_header|connector)$"), "J"),
    (re.compile(r"^Connector", re.IGNORECASE), "J"),
    (re.compile(r"(?:^|:|_)Module(?:_|:)", re.IGNORECASE), "U"),
    (re.compile(r"^Oscillator:", re.IGNORECASE), "U"),
    (re.compile(r"R_(?:Pack|Network)", re.IGNORECASE), "RN"),
    (re.compile(r"^Transistor_|Device:Q_", re.IGNORECASE), "Q"),
    (
        re.compile(
            r"^(?:MCU|Sensor|Interface|Regulator|Amplifier|Memory|Driver|RF)_", re.IGNORECASE
        ),
        "U",
    ),
]
_CHIP_LIB = re.compile(
    r"^(?:74xx\w*|4xxx\w*|Timer\w*|Logic_\w+|Analog(?:_\w+)?|Converter_\w+|Comparator|Reference_\w+"
    r"|Battery_Management|Power_Management|Power_Supervisor|Audio|Video|CPU\w*|DSP_\w+|FPGA_\w+"
    r"|CPLD_\w+|Isolator\w*):|^simple_chip$"
)
_FOOTPRINT = [
    (re.compile(r"^(?:Resistor_|R_\d)|:R_\d"), "R"),
    (re.compile(r"^(?:Capacitor_|CP?_\d)|:CP?_\d"), "C"),
    (re.compile(r"^(?:Inductor_|L_\d)|:L_\d"), "L"),
    (re.compile(r"^(?:LED_|Diode_|D_)|:(?:LED|D)_"), "D"),
    (re.compile(r"^Crystal"), "X"),
    (re.compile(r"^Fuse"), "F"),
    (re.compile(r"^Battery"), "BT"),
    (re.compile(r"^TestPoint"), "TP"),
    (re.compile(r"^MountingHole"), "H"),
    (re.compile(r"^Button_Switch"), "SW"),
    (re.compile(r"^Jumper|:SolderJumper"), "JP"),
    (re.compile(r"^(?:Connector|TerminalBlock)|Pin(?:Header|Socket)_"), "J"),
]
_CHIP_PACKAGE = re.compile(
    r"(?:^|[:_])(?:[A-Z]*QFP|[A-Z]*QFN|[A-Z]*DFN|[A-Z]*SON|[A-Z]*BGA|WLCSP|[A-Z]*SO|[A-Z]*SOP"
    r"|SOIC|SOT|DIP|PDIP|SIP|[A-Z]*LCC|LGA|TO)-?\d"
)
# What symbol libraries outside KiCad's own call these parts.
_SAID = [
    (re.compile(r"\bconn_|\bbus_?(?:isa|pci)", re.IGNORECASE), "J"),
    (re.compile(r"\bR_?Array", re.IGNORECASE), "RN"),
    (re.compile(r"switch(?:es)?:", re.IGNORECASE), "SW"),
    # They clamp a net like a diode, whatever supply pins they have.
    (
        re.compile(r"Power_Protection:|\bESD|\bTVS|PRTR|USBLC|SRV05|RCLAMP|\bTPD\d", re.IGNORECASE),
        "D",
    ),
]
# Known to be something no rule looks at.
_OTHER = re.compile(
    r"relay|potentiometer|trimmer|:POT$|thermistor|varistor|transformer|speaker|buzzer|microphone"
    r"|antenna|motor(?!ola)|heat_?sink|fiducial|logo|mechanical|net-?_?tie|mounting|graphic|symbol:"
    r"|display|nixie|encoder|spice|\b[VI](?:SOURCE|DC|SIN|PULSE|PWL)(?:\b|_)|Device:|stitching"
    r"|housing|solar|surge|spark|jumper|\bCTRIM",
    re.IGNORECASE,
)
_OTHER_REF = {
    "RV", "TH", "RT", "K", "S", "PB", "LS", "BZ", "MK", "AE", "ANT", "FID", "HS", "NT",
    "MH", "LOGO", "G", "REF",
}  # fmt: skip
_RESISTANCE = re.compile(r"\d\s*[kKRΩ\u2126]|ohm", re.IGNORECASE)


def _tokens(ref: str) -> list[tuple[str, bool]]:
    """(letters, followed by a digit) for each piece of a reference: MCU-U1 gives MCU and U."""
    pieces = [re.match(r"([A-Za-z]+)(\d?)", x) for x in re.split(r"[^A-Za-z0-9]+", ref)]
    return [(m[1].upper(), bool(m[2])) for m in pieces if m]


def _main(ref: str) -> str:
    """The piece that names the part: BAT in MCU-BAT1 and in BAT_MCU_1."""
    tokens = _tokens(ref)
    return next((t for t, numbered in tokens if numbered), tokens[0][0] if tokens else "")


def has_prefix(ref: str, *prefixes: str) -> bool:
    """Whether a reference uses one of these letters, also as RV_VOL_1 or AMP-RV1."""
    if ref.startswith(prefixes):
        return True
    return any(numbered and letters in prefixes for letters, numbered in _tokens(ref))


def _by_nature(part: Part) -> tuple[str | None, bool]:
    """The kind that symbol, pins, footprint and value point to, and whether that is certain."""
    lib, footprint = part.lib_id or "", part.footprint or ""
    if _CHIP_LIB.search(lib):
        return "U", True
    drawn = next((kind for pattern, kind in _FOOTPRINT if pattern.search(footprint)), None)
    if drawn in {"J", "TP", "H", "SW", "JP", "BT"}:
        return drawn, False
    text = f"{lib} {footprint} {part.value}"
    if said := next((kind for pattern, kind in _SAID if pattern.search(text)), None):
        return said, False
    pins = [names.tokens(p.name) for p in part.pins]
    found = set().union(*pins)
    if len(part.pins) == 2 and found & {"A", "ANODE"} and found & {"K", "C", "CATHODE"}:
        return "D", True
    if len(part.pins) >= 3:
        if found <= {"G", "S", "D", "GATE", "SOURCE", "DRAIN"} and len(found) == 3:
            return "Q", True
        if found <= {"B", "C", "E", "BASE", "COLLECTOR", "EMITTER"} and len(found) == 3:
            return "Q", True
        fed = any(p.etype == "power_in" or names.is_power_pin(p.name) for p in part.pins)
        grounded = any(names.is_ground_pin(p.name) for p in part.pins)
        if (fed and grounded) or _CHIP_PACKAGE.search(footprint):
            return "U", fed and grounded
    if drawn or len(part.pins) != 2:
        return drawn, False
    if re.search(r"\d\s*[pnuµμm]?F\b", part.value) and values.capacitance(part.value):
        return "C", False
    if re.search(r"\d\s*[nuµμm]?H\b", part.value) and values.inductance(part.value):
        return "L", False
    if _RESISTANCE.search(part.value) and values.resistance(part.value) is not None:
        return "R", False
    return None, False


def kind_of(part: Part) -> str:
    """R, C, L, D, Q, U, J and so on, or "?" when nothing tells what the part is."""
    for pattern, kind in _LIB:
        if part.lib_id and pattern.search(part.lib_id):
            return kind
    tokens, (nature, certain) = _tokens(part.ref), _by_nature(part)
    for numbered in (True, False):
        found = [_REF[t] for t, digit in tokens if t in _REF and digit is numbered]
        # A connector or module on a header can carry supply pins like a chip.
        if found and (
            nature in found or (certain and (nature == "Q" or found[0] not in {"J", "U"}))
        ):
            return nature
        if found:
            return found[0]
    word = _main(part.ref)
    # JTAG1 and JPWR1 are connectors too.
    kind = _WORDS.get(word, "J" if word.startswith("J") else "?")
    return nature or ("?" if kind == "U" and len(part.pins) < 3 else kind)


def is_other(part: Part) -> bool:
    """A relay, logo, thermistor or the like: recognised, but no rule looks at its kind."""
    text = f"{part.lib_id or ''} {part.footprint or ''} {part.value}"
    return bool(_OTHER.search(text)) or _main(part.ref) in _OTHER_REF
