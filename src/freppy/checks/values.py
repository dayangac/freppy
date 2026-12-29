from __future__ import annotations

import math
import re

_SCALE = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3,
    "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "R": 1.0, "": 1.0,
}  # fmt: skip
_UNIT = {
    "R": r"(?:[Ω\u2126]|(?i:ohms?)|R)?",
    "C": r"[Ff]?",
    "L": r"[Hh]?",
}
_NUMBER = r"\d+(?:\.\d+)?|\.\d+"


def _parse(text: str, kind: str) -> float | None:
    prefixes = "mkKMGR" if kind == "R" else "pnuµμm"
    unit = _UNIT[kind]
    # A spaced unit is still part of the value: "10 kΩ".
    text = re.sub(rf"^\s*({_NUMBER})\s+(?=[{prefixes}Ω\u2126oO])", r"\1", text.strip())
    token = re.split(r"[\s,/;_|(]", text, maxsplit=1)[0]
    if match := re.fullmatch(rf"({_NUMBER})([{prefixes}]?){unit}", token):
        number, prefix = match.groups()
        if kind != "R" and not prefix and not re.search(r"[FfHh]$", token):
            return None
        return float(number) * _SCALE[prefix]
    if match := re.fullmatch(rf"(\d*)([{prefixes}])(\d+){unit}", token):
        whole, prefix, fraction = match.groups()
        return float(f"{whole or 0}.{fraction}") * _SCALE[prefix]
    return None


def resistance(text: str) -> float | None:
    return _parse(text, "R")


def capacitance(text: str) -> float | None:
    return _parse(text, "C")


def inductance(text: str) -> float | None:
    return _parse(text, "L")


def in_unit(value: float | None, unit: str, base: str) -> float | None:
    """Convert a datasheet number to its base unit, or None when the unit is something else."""
    unit = unit.strip().replace("μ", "u").replace("µ", "u")
    if value is None or not unit.lower().endswith(base.lower()):
        return None
    prefix = unit[: -len(base)]
    return value * _SCALE[prefix] if prefix in _SCALE else None


_E12 = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2]
_E96 = [round(10 ** (i / 96), 2) for i in range(96)]


def standard(value: float, precise: bool = False) -> float:
    """Nearest E12 value, or E96 when precise."""
    power = 10 ** math.floor(math.log10(value))
    series = _E96 if precise else _E12
    return min((s * p for s in series for p in (power, power * 10)), key=lambda v: abs(v - value))


def ohms(value: float) -> str:
    for scale, suffix in ((1e6, "M"), (1e3, "k")):
        if value >= scale:
            return f"{value / scale:g}{suffix}"
    return f"{value:g}R"


def farads(value: float) -> str:
    for scale, suffix in ((1e-6, "uF"), (1e-9, "nF")):
        if value >= scale * 0.999:
            return f"{value / scale:g}{suffix}"
    return f"{value / 1e-12:g}pF"
