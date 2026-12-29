from __future__ import annotations

import re

from ..models import Design, Part

# Names that vendors use for the same outline. Leadless names overlap too much to separate.
_FAMILIES = {
    "SOT23": r"T?SOT-?23|SOT-?2[56]|SC-?59|SC-?74A?",
    "SC70": r"SC-?70|SC-?88A?|SOT-?323|SOT-?353|SOT-?363",
    "SOT563": r"SOT-?5[56]3|SOT-?666",
    "SOT89": r"SOT-?89",
    "SOT223": r"SOT-?223",
    "TO252": r"TO-?252|(?<!2)DPAK",
    "TO263": r"TO-?263|D2PAK|DDPAK",
    "TO220": r"TO-?220",
    "TO92": r"TO-?92",
    "TSSOP": r"HTSSOP|TSSOP",
    "MSOP": r"MSOP|VSSOP",
    "SSOP": r"(?<![TV])SSOP|QSOP",
    "SOIC": r"SOIC[NW]?|HSOP|(?<![A-Z])SOP|(?<![A-Z])SO(?=-?\d|\b)",
    "LEADLESS": r"[A-Z]*QFN|[A-Z]*DFN|[A-Z0-9]*SON|UFQFPN|MLF|MLP|LFCSP|LLP",
    "QFP": r"[A-Z]*QFP(?!N)",
    "DIP": r"[A-Z]*DIP",
    "WLCSP": r"WLCSP|WCSP|DSBGA",
    "BGA": r"(?<!DS)[A-Z]*BGA",
    "LCC": r"[A-Z]*LCC",
}
# Outlines whose name does not state the lead count.
_BARE = {
    "SOT-23": 3, "SOT-323": 3, "SOT-353": 5, "SOT-363": 6, "SOT-553": 5, "SOT-563": 6,
    "SOT-666": 6, "SOT-89": 3, "SOT-223": 3, "SC-70": 3, "SC-59": 3,
}  # fmt: skip


def families(text: str) -> set[str]:
    text = text.upper().replace("_", " ")
    return {name for name, pattern in _FAMILIES.items() if re.search(pattern, text)}


_TI = {
    "SOIC": "D DR DW DDA", "SOT23": "DBV DBZ DDC DDF", "SC70": "DCK", "SOT563": "DRL",
    "MSOP": "DGK DGS DGN DGQ DCU", "TSSOP": "PW PWP DGG", "SSOP": "DB DBQ DL", "SOT223": "DCY",
    "TO252": "KVU", "TO263": "KTT", "TO220": "KCS KCT", "DIP": "P N NE",
    "QFP": "PT PM PN PZ PAG PHP", "WLCSP": "YFF YZP YBG",
    "LEADLESS": "DSG DRC DRB DRV DSQ RGE RGT RGW RGZ RHB RSA RTE RUG RUK",
}  # fmt: skip


def printed_families(package: str, first_pages: str) -> set[str]:
    """Families named by a datasheet. TI's letter codes count only in a TI datasheet."""
    found = families(package)
    if not found and "texas instruments" in first_pages.lower():
        words = set(re.findall(r"[A-Z]+", package.upper()))
        found = {family for family, codes in _TI.items() if words & set(codes.split())}
    return found


def leads(footprint: str) -> int | None:
    """Lead count stated by a footprint name, without any exposed pad."""
    name = footprint.rsplit(":", 1)[-1].upper()
    if m := re.match(r"T?(SOT|SC)-?(\d+)(?:-(\d+))?(?![\d.])", name):
        # An unknown ending may be a variant with more leads, such as the 14-pin SOT-23 of TI.
        plain = re.fullmatch(r"W?(?:_(?:SC-?\d+(?:-\d+)?|HANDSOLDERING))*", name[m.end() :])
        return int(m[3]) if m[3] else _BARE.get(f"{m[1]}-{m[2]}") if plain else None
    if m := re.match(r"TO-?\d+-(\d+)(?![\d.])", name):
        return int(m[1])
    if m := re.match(r"(?:X2)?[A-Z]+-?(\d+)(?![\d.X])", name):
        return int(m[1]) if families(name) and not name.startswith("TO") else None
    return None


def allowed_counts(design: Design, part: Part) -> set[int]:
    """How many pins a complete table may have. Empty if the package gives no answer."""
    if count := leads(part.footprint or ""):
        return {count, count + 1}
    pads = {p.number for p in design.board.pads if p.ref == part.ref} if design.board else set()
    count = len(pads - {""})
    if not count:
        return set()
    # Dual and quad packages have an even lead count, so an odd total includes an exposed pad.
    return {count, count - 1} if count % 2 and count > 4 else {count}
