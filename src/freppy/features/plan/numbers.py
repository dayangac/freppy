from __future__ import annotations

import re

_SCALE = {"": 1.0, "m": 1e-3, "k": 1e3, "u": 1e-6, "µ": 1e-6}
_NUMBER = r"\d+(?:[.,]\d+)?"
_AMOUNT = re.compile(
    rf"(?<![\w.])((?:{_NUMBER}\s*(?:or|to|and|-|–|/)\s*)*{_NUMBER})\s*-?\s*"
    r"(m|k|u|µ|milli|kilo)?\s*(v|volts?|vdc|vac|a|amps?|amperes?)(?![a-z])",
    re.IGNORECASE,
)


def amounts(text: str, unit: str) -> list[float]:
    """Every number of volts ("V") or amps ("A") in the text, in that unit."""
    found = []
    for match in _AMOUNT.finditer(text):
        numbers, scale, name = match.groups()
        if name[0].upper() != unit:
            continue
        factor = _SCALE[(scale or "")[:1].lower()]
        found += [float(n.replace(",", ".")) * factor for n in re.findall(_NUMBER, numbers)]
    return found


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w.,+-]+", " ", text.lower()).split())


def times(value: float | None, quote: str, description: str) -> int:
    """How many times an amount "each" makes this value, or 0 if the user said nothing like it."""
    if value is None or not re.search(r"\b(?:each|per|every)\b", description, re.IGNORECASE):
        return 0
    for n in range(2, 17):
        if said(value / n, "A", quote, description):
            return n
    return 0


def said(value: float | None, unit: str, quote: str, description: str) -> bool:
    """Whether the user's own words hold this number. The model's quote alone proves nothing."""
    if value is None or not quote.strip() or plain(quote).strip(" .,") not in plain(description):
        return False
    return any(abs(a - value) <= 0.005 * max(value, 1e-3) for a in amounts(quote, unit))
