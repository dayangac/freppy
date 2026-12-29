from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ...checks import values
from ...models import PartFacts

COLOURS = {
    "red",
    "green",
    "blue",
    "white",
    "yellow",
    "orange",
    "amber",
    "pink",
    "purple",
    "uv",
    "ir",
}
# Best first; a later one keeps less of its capacitance.
KINDS_OF_C = ["C0G", "X8R", "X7R", "X7S", "X7T", "X6S", "X5R", "Y5V", "Z5U"]
_N = r"(\d+(?:\.\d+)?|\.\d+)"
_C_KIND = r"(NP0|NPO|C0G|COG|X[5678][RST]|Y5V|Z5U)"


@dataclass(frozen=True)
class Fact:
    value: float | str
    said: str

    @property
    def number(self) -> float:
        return float(self.value)


Traits = dict[str, Fact]


class Read(dict[str, Fact]):
    """Traits that know which of them a rule has looked at."""

    def __init__(self, traits: Traits) -> None:
        super().__init__(traits)
        self.used: set[str] = set()

    def get(self, key: str, default: Any = None) -> Any:
        self.used.add(key)
        return super().get(key, default)

    def __getitem__(self, key: str) -> Fact:
        self.used.add(key)
        return super().__getitem__(key)


def _scaled(number: str, prefix: str) -> float:
    return float(number) * {"m": 1e-3, "u": 1e-6, "k": 1e3}.get(prefix, 1.0)


_TYPED = [
    ("range", rf"(?:supply|input)\s+{_N}\s*V?\s*(?:-|to|\.\.)\s*{_N}\s*V"),
    ("high", rf"(?:supply|input)\s+(?:up\s+)?to\s+{_N}\s*V"),
    ("out", rf"(?:output|gives)\s+{_N}\s*V"),
    ("dropout", rf"drop-?out\s+{_N}\s*(m?)V"),
    ("gate", rf"gate\s+{_N}\s*V"),
    ("signals", rf"signals?\s+(?:up\s+)?(?:to\s+)?{_N}\s*V"),
    ("gain", rf"gain\s+{_N}"),
    ("load", rf"load\s+{_N}\s*pF"),
    ("volts", rf"(?:(?:voltage|rated|stands)\s+)?{_N}\s*V"),
    ("amps", rf"(?:(?:rated\s+)?current\s+)?{_N}\s*(m?)A"),
    ("watts", rf"(?:power\s+)?{_N}\s*(m?)W"),
    ("quarter", r"(?:power\s+)?1/(\d{1,2})\s*W"),
    ("tolerance", rf"(?:tolerance\s+)?(?:\+/?-|±)?\s*{_N}\s*%"),
    ("dielectric", _C_KIND),
    ("colour", rf"(?:colou?r\s+)?({'|'.join(sorted(COLOURS))})"),
]
EXAMPLE = (
    "25V, 1A, 0.25W, 1%, X7R, supply 2.7-5.5V, output 3.3V, dropout 1.1V, gate 2.5V, load 18pF"
)


def _put(found: Traits, key: str, match: re.Match[str], said: str) -> None:
    if key == "range":
        low, high = float(match[1]), float(match[2])
        if low > high:
            raise ValueError(f"the range {match[0]!r} goes the wrong way")
        found["low"], found["high"] = Fact(low, said), Fact(high, said)
        return
    if key == "quarter":
        key, value = "watts", 1 / max(int(match[1]), 1)
    elif key == "dielectric":
        value = match[1].upper().replace("NPO", "C0G").replace("NP0", "C0G").replace("COG", "C0G")
    elif key == "colour":
        value = match[1].lower()
    else:
        value = _scaled(match[1], (match.groups() + ("",))[1] or "")
    if key in found and found[key].value != value:
        raise ValueError(f"two different values for {key}: {found[key].value} and {value}")
    found[key] = Fact(value, said)


def pieces(text: str | None) -> list[str]:
    return [p for x in re.split(r"[,;\n]+", text or "") if (p := " ".join(x.split()))]


def typed(text: str | None, said: str = "you say") -> Traits:
    """Facts as a person types them. What is not understood is refused, never skipped."""
    found: Traits = {}
    for piece in pieces(text):
        for key, pattern in _TYPED:
            if match := re.fullmatch(pattern, piece, re.IGNORECASE):
                _put(found, key, match, said)
                break
        else:
            raise ValueError(f"not understood: {piece[:60]!r}. Write it like: {EXAMPLE}")
    return found


def _one(pattern: str, text: str, flags: int = re.IGNORECASE) -> re.Match[str] | None:
    """The only match, or None if there is none or if they do not agree."""
    found = list(re.finditer(pattern, text, flags))
    return found[0] if found and len({m.group(0).lower() for m in found}) == 1 else None


def main_value(kind: str, text: str) -> float | None:
    if kind == "FB":
        match = _one(rf"(?<![\w.]){_N}\s?(k?)(?:R|Ω|\u2126|ohms?)(?![a-z])", text)
        return _scaled(match[1], match[2].lower()) if match else None
    if kind == "X":
        match = _one(rf"(?<![\w.]){_N}\s?([kM])(?:Hz)?(?!\w)", text, 0)
        return float(match[1]) * {"k": 1e3, "M": 1e6}[match[2]] if match else None
    if kind == "F":
        match = _one(rf"(?<![\w.]){_N}\s?(m?)A(?!\w)", text, 0)
        return _scaled(match[1], match[2]) if match else None
    read = {"R": values.resistance, "C": values.capacitance, "L": values.inductance}.get(kind)
    return read(text) if read else None


def of_value(kind: str, text: str, said: str) -> Traits:
    """What a value such as `100n X7R 16V 10%` says besides its number."""
    found: Traits = {}
    main = main_value(kind, text)
    if main is not None:
        found["main"] = Fact(main, said)
    for key, pattern in (
        ("volts", rf"(?<![\w.]){_N}\s?(k?)V(?!\w)"), ("watts", rf"(?<![\w./]){_N}\s?(m?)W(?!\w)"),
        ("amps", rf"(?<![\w.]){_N}\s?(m?)A(?!\w)"), ("tolerance", rf"(?<![\w.]){_N}\s?%"),
    ):  # fmt: skip
        if match := _one(pattern, text, 0):
            found[key] = Fact(_scaled(match[1], (match.groups() + ("",))[1] or ""), said)
    if match := re.search(r"(?<![\w.])(\d)V(\d)(?!\w)", text):
        found.setdefault("volts", Fact(float(f"{match[1]}.{match[2]}"), said))
    if match := re.search(r"(?<!\d)1/(\d{1,2})\s?W(?!\w)", text):
        found["watts"] = Fact(1 / max(int(match[1]), 1), said)
    if match := _one(rf"(?<![A-Za-z0-9]){_C_KIND}(?![A-Za-z0-9])", text):
        _put(found, "dielectric", match, said)
    words = {w.lower() for w in re.findall(r"[A-Za-z]+", text)}
    if len(shades := words & COLOURS) == 1 and kind == "D":
        found["colour"] = Fact(shades.pop(), said)
    return found


_FIELDS = {
    "volts": r"(?:rated)?voltage(?:rated|rating)?", "tolerance": r"tolerance", "watts": r"power(?:rating|watts)?",
    "amps": r"(?:rated)?current(?:rating)?", "dielectric": r"dielectric|temperaturecoefficient|tempco",
}  # fmt: skip


def of_fields(fields: dict[str, str], kind: str = "") -> Traits:
    found: Traits = {}
    if kind in {"R", "C", "L"}:
        about = " ".join(v for k, v in fields.items() if k.lower() == "description")
        told = of_value("", about, "its description")
        found = {k: told[k] for k in ("tolerance", "dielectric") if k in told}
    for name, text in fields.items():
        plain = re.sub(r"[^a-z]", "", name.lower())
        key = next((k for k, p in _FIELDS.items() if re.fullmatch(p, plain)), None)
        if key and (fact := of_value("", text, f"the field {name[:30]}").get(key)):
            found[key] = fact
    return found


_WATTS = {"0201": 0.05, "0402": 0.0625, "0603": 0.1, "0805": 0.125, "1206": 0.25, "1210": 0.5, "2010": 0.75, "2512": 1.0,
          "DIN0204": 0.125, "DIN0207": 0.25, "DIN0309": 0.5, "DIN0411": 1.0}  # fmt: skip


def size_of(footprint: str | None) -> str | None:
    """The size in inches from a KiCad name such as R_0603_1608Metric; the metric one is no answer."""
    name = (footprint or "").rpartition(":")[2]
    match = re.match(r"[A-Za-z]+_(\d{4})_\d{4}Metric", name) or re.search(r"_(DIN\d{4})_", name)
    return match[1] if match else None


def usual_watts(footprint: str | None) -> Fact | None:
    size = size_of(footprint)
    return Fact(_WATTS[size], f"usual for {size}") if size in _WATTS else None


def _kind_words(library: str, text: str) -> str | None:
    low = text.lower()
    if library == "Diode":
        many = r"\bdual\b|double|array|bridge|series|triple|quad|common"
        if re.search(many, low):
            return None
        for word, pattern in (
            ("tvs", r"tvs|transient|transil"), ("zener", r"zener"), ("schottky", r"schottky"),
            ("switching", r"switching"), ("rectifier", r"rectifier"),
        ):  # fmt: skip
            if re.search(pattern, low):
                return word
        return None
    if re.search(r"\bdual\b|double|matched|array|pair|/[np]-ch|[pn]np/[pn]pn|mirror", low):
        return None
    if library == "Transistor_FET":
        for word, pattern in (
            ("N-channel", r"\bn-?ch|nmos|n-mos"),
            ("P-channel", r"\bp-?ch|pmos|p-mos"),
        ):
            if re.search(pattern, low):
                odd = re.search(r"jfet|depletion|\bgan\b|\bsic\b|silicon carbide|vhf", low)
                return f"{odd[0]} {word}" if odd else word
    if library == "Transistor_BJT":
        for word in ("NPN", "PNP"):
            if word.lower() in low:
                odd = re.search(r"darlington|digital|bias|igbt", low)
                return f"{odd[0]} {word}" if odd else word
    return None


def of_library(library: str, text: str) -> Traits:
    """What the description of a part in KiCad's library says. Two numbers for one thing are none."""
    said, found = "KiCad's library", {}
    if word := _kind_words(library, text):
        found["type"] = Fact(word, said)
    amps = rf"(?<![\w.])-?{_N}\s*-?\s*(m?)A\b"
    if library == "Regulator_Linear":
        found["type"] = Fact("negative" if "negative" in text.lower() else "positive", said)
        if match := _one(rf"{amps}", text):
            found["amps"] = Fact(_scaled(match[1], match[2].lower()), said)
        span = _one(rf"(?<![\w.]){_N}\s?V?\s?-\s?{_N}\s?V,?\s+input", text)
        if span:
            found["low"], found["high"] = Fact(float(span[1]), said), Fact(float(span[2]), said)
        if not re.search(r"adjust", text, re.IGNORECASE):
            out = _one(
                rf"(?<![\w.-]){_N}\s?V\s+(?:fixed\s+)?(?:positive\s+)?output|(?:fixed output|vout\s?=)\s*{_N}\s?V",
                text,
            )
            if out:
                found["out"] = Fact(float(out[1] or out[2]), said)
        return found
    volts = {"Transistor_FET": rf"-?{_N}\s?V\s+Vds", "Transistor_BJT": rf"-?{_N}\s?V\s+Vce",
             "Diode": rf"(?<![\w.]){_N}\s?V\b"}.get(library)  # fmt: skip
    current = {
        "Transistor_FET": rf"{amps}\s+Id\b",
        "Transistor_BJT": rf"{amps}\s+Ic\b",
        "Diode": amps,
    }.get(library)
    if library == "Diode" and re.search(r"ifsm|ifrm|surge|peak", text, re.IGNORECASE):
        current = None
    if volts and (match := _one(volts, text)):
        found["volts"] = Fact(float(match[1]), said)
    if current and (match := _one(current, text)):
        found["amps"] = Fact(_scaled(match[1], match[2].lower()), said)
    return found


_SUPPLY = re.compile(
    r"(?:recommended |operating )*(?:supply|input)(?: operating)? voltage(?: range)?(?:,? \(?(?:VCC|VDD|VIN|VI|V\+)\)?)?",
    re.IGNORECASE,
)


def of_sheet(facts: PartFacts | None) -> Traits:
    """Limits that an earlier check read in the data sheet."""
    found: Traits = {}
    for limit in facts.limits if facts else []:
        page = (
            f"data sheet page {limit.cite.page}" if limit.cite and limit.cite.page else "data sheet"
        )
        low, high = (values.in_unit(x, limit.unit, "V") for x in (limit.min, limit.max))
        if limit.kind == "recommended" and _SUPPLY.fullmatch(limit.parameter.strip()):
            if low is None or high is None or "low" in found:
                continue
            found["low"], found["high"] = Fact(low, page), Fact(high, page)
        elif limit.kind == "recommended" and re.fullmatch(
            r"output current", limit.parameter.strip(), re.IGNORECASE
        ):
            most = values.in_unit(limit.max, limit.unit, "A")
            if most is not None:
                found.setdefault("amps", Fact(most, page))
        elif (
            re.fullmatch(r"drop-?\s?out voltage", limit.parameter.strip(), re.IGNORECASE)
            and high is not None
        ):
            found["dropout"] = max(
                found.get("dropout", Fact(0.0, page)), Fact(high, page), key=lambda f: f.number
            )
    return found
