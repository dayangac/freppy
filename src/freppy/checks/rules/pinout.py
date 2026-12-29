from __future__ import annotations

import re

from ...models import Part, Pin
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule

_SYNONYMS = {
    word: group
    for group, words in {
        "GND": "GND VSS AGND DGND PGND SGND VSSA GNDA EP EPAD PAD TAB DAP PPAD EXPOSEDPAD THERMALPAD",
        "VCC": "VCC VDD VDDA AVDD DVDD AVCC DVCC VS V+ VIN IN VI VM PVIN AVIN VSUP VCCA INPUT VBAT",
        "OUT": "OUT VOUT VO OUTPUT",
        "EN": "EN ENABLE CE SHDN SHUTDOWN ON STBY STB SD OE",
        "FB": "FB VFB ADJ FEEDBACK SENSE VSENSE",
        "BP": "BP BYP BYPASS NR CBYP",
        "SW": "SW LX PH",
        "BST": "BST BOOT CB BS CBOOT VBST",
        "CLK": "SCL SCK SCLK CLK SPC SCLX",
        "DIN": "SDA SDI MOSI DIN SI DI SDIO IO0 COPI",
        "DOUT": "MISO SDO DOUT SO DO IO1 CIPO Q",
        "CS": "CS NSS SS CSB CSN CE",
        "RESET": "RESET RST MR",
        "IN+": "IN+ INP +IN +",
        "IN-": "IN- INN -IN -",
        "TX": "TX TXD",
        "RX": "RX RXD",
        "D+": "D+ DP USBDP USBD+",
        "D-": "D- DM USBDM USBD-",
        "A": "A ANODE",
        "K": "K C CATHODE COLLECTOR",
        "G": "G GATE",
        "S": "S SOURCE",
        "D": "D DRAIN",
        "B": "B BASE",
        "E": "E EMITTER",
    }.items()
    for word in words.split()
}  # fmt: skip
_CE = {"CE": {"EN", "CS"}, "D": {"D", "DIN"}, "S": {"S"}, "Q": {"DOUT"}}
_ACTIVE_LOW = re.compile(r"^N(?=RST|RESET|CS|SS|OE|EN|SHDN|FAULT|INT|WR|RD|CE|IRQ|ALERT|MR|STBY)")
_NO_INFORMATION = re.compile(r"(?:PIN)?_?\d*|N/?C\d*|DNC|DNU|RSVD|RESERVED")
_FAMILIES = [
    ("QFN", r"(?:[UVWTL]*QFP?N|DFN|[WVUX]*SON|MLF|LFCSP)"),
    ("QFP", r"[LTVH]*QFP"),
    ("TSSOP", r"H?T?SSOP"),
    ("MSOP", r"(?:MSOP|VSSOP|UMAX)"),
    ("SO", r"(?:H?SOIC|SOP|SO)"),
    ("DIP", r"P?DIP"),
    ("BGA", r"(?:[A-Z]*BGA|WLCSP|DSBGA)"),
]


def _package(text: str | None) -> tuple[str, int | None] | None:
    """Family and pin count: "TSSOP-20_4.4x6.5mm" and "20-TSSOP" both give ("TSSOP", 20)."""
    name = re.sub(r"[_ ()]+", "-", (text or "").upper().rsplit(":", 1)[-1])
    if match := re.search(r"(?<![A-Z])(SOT|SC|TO)-?(\d+)(?:-(\d+))?", name):
        return f"{match[1]}{match[2]}", int(match[3]) if match[3] else None
    for family, pattern in _FAMILIES:
        if match := re.search(rf"(?:(\d+)-?)?(?<![A-Z]){pattern}(?:-?(\d+))?(?![A-Z])", name):
            count = match[1] or match[2]
            return family, int(count) if count else None
    return None


def _same_package(a: str | None, b: str | None) -> bool | None:
    ours, theirs = _package(a), _package(b)
    if not ours or not theirs:
        return None
    if ours[0] != theirs[0]:
        return False
    return not (ours[1] and theirs[1]) or ours[1] == theirs[1]


def _forms(name: str) -> set[str]:
    """Spellings of one pin name that mean the same: overbars, active-low marks, separators."""
    found = set()
    for token in names.tokens(name):
        first, *rest = re.split(r"(?<=\w)-(?=\w)", token)
        # PF0-OSC_IN and JTMS-SWDIO each hold two names; TX-O holds one and a direction.
        for piece in {token, first, *(x for x in rest if len(x) > 2)}:
            text = piece.strip("!#*\\").replace("_N", "") if piece.endswith("_N") else piece
            text = re.sub(r"(?<=\w)[_ ](?=\w)", "", text.strip("!#*\\"))
            found.add(_ACTIVE_LOW.sub("", text))
    return {form for form in found if form and not _NO_INFORMATION.fullmatch(form)}


def _groups(forms: set[str]) -> set[tuple[str, str]]:
    """Synonym group and channel number; numbering on supply and ground pins means nothing."""
    found = set()
    for form in forms:
        base = re.sub(r"(?<=[A-Z])\d+$", "", form)
        for word in {form, base}:
            groups = _CE.get(word, {_SYNONYMS[word]} if word in _SYNONYMS else set())
            plain = word == form or "GND" in groups or word in {"VCC", "VDD", "VS"}
            found |= {(group, "" if plain else form[len(base) :]) for group in groups}
    return found


def _agree(a: set[str], b: set[str]) -> bool:
    if a & b:
        return True
    left, right = _groups(a), _groups(b)
    if any(g == h and (m == n or not m or not n) for g, m in left for h, n in right):
        return True
    pairs = [sorted((x, y), key=len) for x in a for y in b]
    # PA1 is not a short form of PA10.
    return any(
        len(x) >= 3 and y.startswith(x) and not (x[-1].isdigit() and y[len(x)].isdigit())
        for x, y in pairs
        if len(x) < len(y)
    )


def _opposed(a: set[str], b: set[str]) -> bool:
    """One side is plainly a supply or ground pin and the other plainly something else."""
    left, right = ({group for group, _ in _groups(x)} for x in (a, b))
    if len(left) != 1 or len(right) != 1 or left == right:
        return False
    return bool((left | right) & {"GND", "VCC"})


@rule("pinout-mismatch", "Symbol pinout contradicts the datasheet", "error", ["facts"])
def pinout_mismatch(c: Circuit):
    for part in c.parts:
        facts = c.facts.get(part.ref)
        same = _same_package(part.footprint, facts.package) if facts else None
        # A table for another package says nothing about this one.
        if not facts or same is False:
            continue
        sheet = {f.number: f for f in facts.pins if f.cite and _forms(f.name)}
        literal = {n: _forms(f.name) for n, f in sheet.items()}
        full = {n: literal[n].union(*map(_forms, f.alternates)) for n, f in sheet.items()}
        compared = [(p, _forms(p.name)) for p in part.pins if p.number in sheet and _forms(p.name)]
        homes: dict[str, str] = {}
        wrong: list[Pin] = []
        for pin, mine in compared:
            if _agree(mine, full[pin.number]):
                continue
            places = [n for n in literal if mine & literal[n]]
            if len(places) == 1 and part.pin(places[0]):
                homes[pin.number] = places[0]
            elif not places and not _opposed(mine, literal[pin.number]):
                continue
            wrong.append(pin)
        if not wrong or (len(wrong) == 1 and not _opposed_pin(wrong[0], literal)):
            continue
        yield _hit(c, part, wrong, homes, len(compared), same)


def _opposed_pin(pin: Pin, literal: dict[str, set[str]]) -> bool:
    return _opposed(_forms(pin.name), literal[pin.number])


def _hit(
    c: Circuit,
    part: Part,
    wrong: list[Pin],
    homes: dict[str, str],
    compared: int,
    same: bool | None,
) -> Hit:
    facts = c.facts[part.ref]
    sheet = {f.number: f for f in facts.pins}
    package = facts.package or "package not stated"
    listed = "; ".join(
        f"pin {p.number}: symbol {p.name}, datasheet {sheet[p.number].name}" for p in wrong[:12]
    )
    more = f"; and {len(wrong) - 12} more" if len(wrong) > 12 else ""
    pair = [p.number for p in wrong]
    if len(wrong) == 2 and homes == {pair[0]: pair[1], pair[1]: pair[0]}:
        title = f"{part.ref} pins {pair[0]} and {pair[1]} are swapped against the datasheet"
        cause = "The symbol has these two pins exchanged."
        confidence = 0.9
    elif len(wrong) >= 3 and 2 * len(wrong) > compared:
        title = f"{part.ref} symbol has the pinout of another package or part"
        cause = (
            f"{len(wrong)} of {compared} compared pins disagree, so the symbol was probably drawn "
            "for a different package or variant."
        )
        confidence = 0.85
    elif len(wrong) == 1:
        title = f"{part.ref} pin {pair[0]} disagrees with the datasheet"
        cause = "One pin has a different role in the datasheet."
        confidence = 0.7
    else:
        title = f"{part.ref} pins {', '.join(pair[:8])} disagree with the datasheet"
        cause = f"{len(wrong)} of {compared} compared pins disagree."
        confidence = 0.85
    return Hit(
        title=title,
        detail=(
            f"{cause} {listed}{more}. Datasheet table: {facts.mpn}, {package}. The nets will reach "
            f"the wrong pins of the real part.{c.partly_note(part)}"
        ),
        locations=[at(part, p, c.net(part, p)) for p in wrong],
        evidence=[c.cite_part(part), *(sheet[p.number].cite for p in wrong[:12])],
        # Without a stated package the table may belong to another one.
        confidence=confidence if same else round(confidence - 0.2, 2),
        severity="error" if len(wrong) > 1 and not facts.partly_verified else "warning",
    )
