from __future__ import annotations

import re
from dataclasses import dataclass

# Fine-pitch gull-wing names overlap between makers, so they count as one family.
_FOOTPRINTS = [
    ("QFN", r"[UVWTLHX]*QFP?N|[UVWXT]*DFN|[WVUX]*SON|MLF|LFCSP"),
    ("QFP", r"[LTVH]*QFP"),
    ("fine-pitch SOP", r"H?T?SSOP|MSOP|VSSOP|QSOP|UMAX"),
    ("SOIC", r"H?SOIC|SOP|SO"),
    ("DIP", r"P?DIP"),
    ("BGA", r"[A-Z]*BGA|WLCSP|DSBGA"),
]
_OUTLINES = {
    "SOT23": "SOT-23", "SC70": "SC-70", "SOT353": "SC-70", "SOT363": "SC-70", "SOT323": "SC-70",
    "SOT223": "SOT-223", "SOT89": "SOT-89", "TO220": "TO-220", "TO252": "TO-252",
    "TO263": "TO-263", "TO92": "TO-92",
}  # fmt: skip


@dataclass(frozen=True)
class Package:
    family: str
    pins: int | None = None
    body_mil: int | None = None


def from_footprint(footprint: str | None) -> Package | None:
    name = re.sub(r"[_ ()]+", "-", (footprint or "").upper().rsplit(":", 1)[-1])
    if match := re.match(r"(SOT|SC|TO)-?(\d+)(?:-(\d+))?(?![\d.])", name):
        family = _OUTLINES.get(f"{match[1]}{match[2]}")
        count = int(match[3]) if match[3] and family in {"SOT-23", "TO-220"} else None
        return Package(family, count) if family else None
    for family, pattern in _FOOTPRINTS:
        if not (match := re.match(rf"(?:{pattern})(?:-?(\d+))?(?![A-VX-Z\d.])", name)):
            continue
        body = re.search(r"-(\d+(?:\.\d+)?)X\d+(?:\.\d+)?MM", name)
        width = float(body[1]) if body and family == "SOIC" else 0
        mil = 150 if 3.7 <= width <= 4.1 else 208 if 5.0 <= width <= 5.5 else None
        return Package(family, int(match[1]) if match[1] else None, mil)
    return None


def _table(text: str) -> dict[str, Package]:
    found = {}
    for entry in text.split(";"):
        family, codes = entry.split(":")
        for code in codes.split():
            name, _, pins = code.partition("=")
            found[name] = Package(family.strip(), int(pins) if pins else None)
    return found


_TI_PARTS = re.compile(
    r"(?:ADS|AFE|AMC|BQ|CD|DAC|DRV|HDC|INA|ISO|LM[CRVZ]?|LP|MSP|NE|OPA|PCA|PCM|PGA|REF|SN|TAS|TCA"
    r"|TCAN|THVD|TL[CV]?|TMAG|TMP|TMUX|TPA|TPD|TPS|TRS|TS|TUSB|TX[BSU]|UCC?|ULN|XTR)\d"
)
_TI = _table(
    "QFN: RHB=32 RGE=24 RGT=16 RTE=16 RSA=16 RGZ=48 RGW=20 RGC=64 RHA=40 DRV=6 DSG=8 DRC=10 DRB=8;"
    "QFP: PBS=32 PT=48 PM=64 PN=80 PZ=100;"
    "fine-pitch SOP: PW PWP DGK=8 DGS=10 DGN=8 DGQ=10 DCU=8 DB DBQ;"
    "SOIC: D DR DW DDA=8; SOT-23: DBV DBZ=3; SC-70: DCK; SOT-223: DCY; TO-263: KTT; TO-220: KCS KCT"
)
_MICROCHIP = _table(
    "DIP: P; SOIC: SN=8 SL=14 SM=8 SO OA=8; QFP: PT; QFN: ML MF MC MQ;"
    "fine-pitch SOP: SS ST MS UN; SOT-23: OT CH TT; SC-70: LT; TO-92: TO; SOT-223: DB; TO-220: AB"
)
_ATMEL = _table("QFP: AU AUR; QFN: MU MUR; DIP: PU; SOIC: SU SUR SSU SSUR")
_ADI = _table("SOIC: R RW; fine-pitch SOP: RU RM RS; QFN: CP; QFP: ST; DIP: N; SC-70: KS")
_ST_FAMILY = {"T": "QFP", "U": "QFN"}
_ST_PINS = {"G": 28, "K": 32, "T": 36, "C": 48, "R": 64, "V": 100, "Z": 144, "I": 176}
_FLASH = [
    (r"W25Q\d+[A-Z]{2}(?:SS|S)I", 208), (r"W25Q\d+[A-Z]{2}SNI", 150),
    (r"IS25[LW][PQ]\d+[A-Z]?-?JB", 208), (r"IS25[LW][PQ]\d+[A-Z]?-?JN", 150),
    (r"GD25[QLB]\d+[A-Z]SI", 208), (r"GD25[QLB]\d+[A-Z]TI", 150),
    (r"MX25[LUR]\d+\w*?M2I", 208), (r"MX25[LUR]\d+\w*?M1I", 150),
]  # fmt: skip


def from_part_number(number: str | None) -> Package | None:
    """The package a maker's order code states, or None when the code is not a known one."""
    code = (number or "").upper().strip()
    if match := re.match(r"STM32[A-Z]\w{3}([A-Z])[0-9A-Z]([TU])[\dX]", code):
        return Package(_ST_FAMILY[match[2]], _ST_PINS[match[1]]) if match[1] in _ST_PINS else None
    for pattern, mil in _FLASH:
        if re.match(pattern, code):
            return Package("SOIC", 8, mil)
    if match := re.match(r"AT(?:MEGA|TINY|X?MEGA|SAM)\w+-\d*([A-Z]+)$", code):
        return _ATMEL.get(match[1])
    if match := re.match(r"(?:DSPIC|PIC|MCP|2[345](?:AA|LC|FC)|93)[-\w]+/([A-Z]{1,2})$", code):
        return _MICROCHIP.get(match[1])
    if match := re.match(
        r"AD[A-Z]{0,3}\d+[A-Z]??[ABCJKSTWY](R[UMSW]?|CP|ST|KS|N)Z(?:-[-\w]+)?$", code
    ):
        return _ADI.get(match[1])
    if _TI_PARTS.match(code):
        text = re.sub(r"(?:-?Q1|[GE]4)$", "", code)
        for ti, package in sorted(_TI.items(), key=lambda x: -len(x[0])):
            # Short codes also end other codes (DAD, RHD), so ask for a known grade and a reel mark.
            short = len(ti) < 3
            grade, tail = (r"[ABCEMQ]?[CIMQ]?|A", "R") if short else (r"[A-Z]{0,4}?", "[RT]?")
            if re.search(rf"\d(?:{grade}){ti}{tail}$", text):
                return package
    return None


def contradicts(part: Package, footprint: Package) -> bool:
    if part.family != footprint.family:
        return True
    if part.body_mil and footprint.body_mil:
        return part.body_mil != footprint.body_mil
    # The footprint's count may include an exposed pad.
    return bool(part.pins and footprint.pins and footprint.pins - part.pins not in {0, 1})
