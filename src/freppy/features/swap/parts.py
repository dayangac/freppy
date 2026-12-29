from __future__ import annotations

import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import lru_cache

from ...author.symbols import SymbolError, _symbols, load_symbol, search_symbols
from ...checks.kinds import kind_of
from ...ingest.sexpr import atom, children, parse
from ...models import Part, PartFacts, PartShape, Pin
from ...parts import PartError, load_part, search_parts
from ...parts.kicad import PROJECT, find_footprint
from .facts import Traits, of_fields, of_library, of_sheet, of_value, typed
from .model import Ask, Hit

_SOURCE = re.compile(r"[\w.+\- ,()]{1,80}:[\w.+\- ,()#]{1,160}")
_DRAWN = [
    ("R", r"^Resistor_|^R_"), ("C", r"^Capacitor_|^CP?_"), ("L", r"^Inductor_|^L_"), ("D", r"^(?:LED|Diode)_|^D_"),
    ("X", r"^Crystal"), ("F", r"^Fuse"), ("J", r"^Connector|^TerminalBlock"), ("SW", r"^Button_Switch"), ("JP", r"^Jumper"),
]  # fmt: skip
RATED = ("Regulator_Linear", "Transistor_FET", "Transistor_BJT", "Diode")
PLAIN = {"R", "C", "L", "FB", "F"}


@dataclass
class Chosen:
    """The new part as far as it is known."""

    value: str
    kind: str
    footprint: str | None
    shape: PartShape | None = None
    symbol: str | None = None
    pins: list[Pin] = field(default_factory=list)
    traits: Traits = field(default_factory=dict)
    description: str = ""
    datasheet: str = ""
    # Whether anything shows that the pin numbers belong to this footprint.
    numbered: str = ""
    doubt: str = ""
    # A capacitor with a plus side.
    polar: bool = False


def code_of(text: str | None) -> str:
    """An order code without its separators, or nothing if the text is none."""
    code = re.sub(r"[\s_]+", "", (text or "").upper())
    return code if len(code) >= 4 and re.search(r"\d", code) and re.search(r"[A-Z]", code) else ""


def symbol_info(source: str | None) -> dict | None:
    found = _symbols().get(source or "")
    return found[3] if found else None


def filters(source: str) -> list[str]:
    seen, at = set(), source
    while at and at not in seen:
        seen.add(at)
        info = symbol_info(at) or {}
        if info.get("ki_fp_filters"):
            return info["ki_fp_filters"].split()
        at = f"{source.partition(':')[0]}:{info['extends']}" if info.get("extends") else ""
    return []


def is_for(source: str, footprint: str | None) -> bool:
    """Whether the library says that this symbol and this footprint belong together."""
    if not footprint:
        return False
    if (symbol_info(source) or {}).get("Footprint") == footprint:
        return True
    name = footprint.rpartition(":")[2].lower()
    return any(
        fnmatchcase(footprint.lower() if ":" in f else name, f.lower()) for f in filters(source)
    )


def rated_symbol(*texts: str | None) -> str | None:
    """The one library part of this very name among those whose text states ratings."""
    for text in texts:
        if not code_of(text):
            continue
        found = [
            s for lib in RATED if symbol_info(s := f"{lib}:{(text or '').strip()}") is not None
        ]
        if len(found) == 1:
            return found[0]
    return None


def library_traits(source: str | None) -> Traits:
    library = (source or "").partition(":")[0]
    if library not in RATED or source is None:
        return {}
    return of_library(library, load_symbol(source).description)


def library_kind(source: str) -> str | None:
    """The type that a symbol stands for, also of a general one such as Q_NPN_BEC."""
    library = source.partition(":")[0]
    text = load_symbol(source).description
    if library == "Device":
        library = (
            "Transistor_BJT"
            if re.search(r"[np]{3} transistor", text, re.IGNORECASE)
            else "Transistor_FET"
            if "MOSFET" in text
            else ""
        )
    found = of_library(library, text).get("type")
    return str(found.value) if found else None


@lru_cache(maxsize=64)
def units_of(source: str) -> dict[str, str]:
    """Pin number to the unit of the symbol, so that two halves of a chip are not mixed up."""
    table, owner = _symbols(), source
    seen = set()
    while (parent := table[owner][3].get("extends")) and owner not in seen:
        seen.add(owner)
        owner = f"{source.partition(':')[0]}:{parent}"
    path, start, end, _ = table[owner]
    text = path.read_text(encoding="utf-8", errors="replace")[start:end].rstrip()
    try:
        root = parse(text)
    except ValueError:
        root = parse(text[: text.rfind(")")])
    found: dict[str, str] = {}
    for unit in children(root, "symbol"):
        number = str(unit[1]).rsplit("_", 2)
        for pin in children(unit, "pin"):
            if len(number) == 3 and (n := atom(pin, "number")):
                found.setdefault(n, number[1])
    return found


def numbers_of(shape: PartShape) -> list[str]:
    found = [
        p.number for p in shape.pads
        if p.number and p.plated and any(x.endswith(".Cu") for x in p.layers)
    ]  # fmt: skip
    return list(dict.fromkeys(found))


def drawn_kind(footprint: str | None) -> str | None:
    library, _, name = (footprint or "").rpartition(":")
    return next((k for k, p in _DRAWN if re.search(p, library) or re.search(p, name)), None)


def is_polar_cap(part_lib: str | None, footprint: str | None, value: str = "") -> bool:
    text = f"{part_lib or ''} {footprint or ''}"
    return bool(
        re.search(r"C_Polarized|:CP_|Capacitor_Tantalum|Tantalum", text)
        or re.search(r"tantal|electrolyt|\belko\b|polymer", value, re.IGNORECASE)
    )


def shape_of(source: str) -> PartShape:
    if not _SOURCE.fullmatch(source) or source.endswith((".kicad_mod", ".json", ".kicad_pcb")):
        raise ValueError(f"{source[:80]!r} is no library part. Write Library:Name")
    library, _, name = source.partition(":")
    if find_footprint(library, name) is None:
        raise ValueError(f"there is no footprint {source[:120]} in the libraries")
    try:
        return load_part(source)
    except (PartError, OSError) as exc:
        raise ValueError(str(exc)) from None


_ORDER = re.compile(r"\s*([A-Za-z]?[A-Za-z0-9]{1,4})\s*[ :=]\s*(\S{1,30})\s*")


def typed_pins(text: str) -> list[Pin]:
    """An order such as `1 GND, 2 VO, 3 VI`."""
    found = []
    for piece in re.split(r"[,;\n]+", text):
        if not piece.strip():
            continue
        match = _ORDER.fullmatch(piece)
        if not match:
            raise ValueError(
                f"not understood: {piece.strip()[:40]!r}. Write the pins like: 1 GND, 2 VO, 3 VI"
            )
        etype = "no_connect" if match[2].upper() in {"NC", "N/C"} else "unspecified"
        found.append(Pin(number=match[1], name=match[2], etype=etype))
    if len({p.number for p in found}) != len(found):
        raise ValueError("a pin number is there twice")
    return found


def old_traits(part: Part, kind: str, facts: PartFacts | None, ask: Ask) -> Traits:
    name = (part.lib_id or "").rpartition(":")[2]
    own = part.lib_id if code_of(name) and code_of(name) == code_of(part.value) else None
    known = library_traits(rated_symbol(part.mpn, part.value) or own)
    told = of_value(kind, part.value, "the value on the board")
    if kind == "U" and symbol_info(part.lib_id) and "type" in (of := library_traits(part.lib_id)):
        known = {"type": of["type"]} | known
    return known | of_sheet(facts) | of_fields(part.fields, kind) | told | typed(ask.old_facts)


def with_poles(
    kind: str, polar: bool, pins: list[Pin], footprint: str | None, source: str | None
) -> list[Pin]:
    """Names for the two ends, where KiCad's own libraries always number them the same way."""
    if (
        len(pins) != 2
        or any(p.name.strip("~ ") for p in pins)
        or {p.number for p in pins} != {"1", "2"}
    ):
        return pins
    # Only the common packages; some others start counting at the other end.
    drawn = re.fullmatch(
        r"(?:Capacitor|LED|Diode)_(?:SMD|THT|Tantalum_SMD):(CP|LED|D)_(?:EIA|Elec|Radial|Axial|\d{4}_\d{4}Metric|"
        r"D\d|DO-|SOD|SM[ABCF](?![A-Za-z])|MELF|MiniMELF|MicroMELF).*",
        footprint or "",
    )
    ends = None
    if kind == "C" and polar and (source and "Polarized" in source or drawn):
        ends = ("+", "-")
    elif kind == "D" and drawn and drawn[1] != "CP":
        ends = ("K", "A")
    return (
        [
            p.model_copy(update={"name": n})
            for p, n in zip(sorted(pins, key=lambda p: p.number), ends, strict=True)
        ]
        if ends
        else pins
    )


def choose(old: Part, kind: str, ask: Ask) -> Chosen:
    source = (ask.part or "").strip() or None
    footprint = (ask.footprint or "").strip() or None
    symbol = None
    if source:
        if symbol_info(source) is not None:
            symbol = source
        else:
            shape_of(source)
            if footprint and footprint != source:
                raise ValueError("name one footprint, not two")
            footprint = source
    value = (ask.value or "").strip()
    try:
        sheet = load_symbol(symbol) if symbol else None
    except SymbolError as exc:
        raise ValueError(str(exc)) from None
    if not value:
        generic = symbol and symbol.startswith("Device:")
        named = symbol and (not generic or kind not in PLAIN | {"X"} and symbol != old.lib_id)
        value = symbol.partition(":")[2] if symbol and named else old.value
    if sheet and symbol and not footprint:
        # The pads that are there already are the best ones, because the tracks can stay.
        library, _, name = sheet.footprint.partition(":")
        same_count = len(sheet.pins) == len(old.pins)
        if old.footprint and same_count and is_for(symbol, old.footprint):
            footprint = old.footprint
        elif name and find_footprint(library, name):
            footprint = sheet.footprint
        elif kind not in PLAIN:
            raise ValueError(f"{symbol} comes in several packages. Name the footprint of yours")
    footprint = footprint or old.footprint
    same = footprint == old.footprint
    shape = None if same else shape_of(footprint or "")
    made = Chosen(value=value, kind=kind, footprint=footprint, shape=shape, symbol=symbol,
                  description=sheet.description if sheet else "",
                  datasheet=sheet.datasheet if sheet and sheet.datasheet != "~" else "")  # fmt: skip
    if symbol:
        made.kind = kind_of(Part(ref="", value=value, lib_id=symbol, footprint=footprint,
                                 pins=[Pin(number=p.number, name=p.name, etype=p.etype) for p in sheet.pins]))  # fmt: skip
    _number(made, old, kind, ask, same)
    # A chosen symbol counts, not another one that happens to carry the typed name.
    rated = symbol or rated_symbol(value)
    made.traits = library_traits(rated) | of_value(made.kind, value, "its value") | typed(ask.facts)
    return made


def _number(made: Chosen, old: Part, kind: str, ask: Ask, same: bool) -> None:
    """Find the names of its pins, and what shows that they belong to these pads."""
    pads = [p.number for p in old.pins] if same or made.shape is None else numbers_of(made.shape)
    known = code_of(made.value) and code_of(made.value) in {code_of(old.value), code_of(old.mpn)}
    library = None if made.symbol else _named(made.value, made.footprint)
    if ask.pins:
        made.pins, made.numbered = typed_pins(ask.pins), "you say"
    elif made.symbol or library:
        source = made.symbol or library or ""
        made.pins = [
            Pin(number=p.number, name=p.name, etype=p.etype) for p in load_symbol(source).pins
        ]
        if is_for(source, made.footprint):
            made.numbered = f"KiCad's symbol {source}"
        elif made.kind not in {"R", "L", "FB", "F"}:
            made.doubt = f"KiCad does not list {made.footprint} for {source}, so its pin numbers may be others."
        made.symbol = source
    elif same and (known or kind in PLAIN | {"J", "X", "D"} or made.value == old.value):
        made.pins = [Pin(number=p.number, name=p.name, etype=p.etype) for p in old.pins]
        if known or kind not in {"X", "D"} or len(old.pins) == 2:
            made.numbered = "the same pads as before"
    elif made.shape is not None and made.shape.pin_names:
        named = made.shape.pin_names
        made.pins = [Pin(number=n, name=named.get(n, "")) for n in pads]
        made.numbered = "the names in the part file"
    else:
        made.pins = [Pin(number=n) for n in pads]
    made.polar = kind == "C" and is_polar_cap(made.symbol, made.footprint, made.value)
    if (
        same
        and kind == "C"
        and not made.symbol
        and is_polar_cap(old.lib_id, old.footprint, old.value)
    ):
        # Whoever puts another one on the same pads means one of the same sort.
        made.polar = True
        if {p.number for p in made.pins} == {"1", "2"}:
            made.pins = [
                p.model_copy(update={"name": "+" if p.number == "1" else "-"}) for p in made.pins
            ]
    made.pins = with_poles(made.kind, made.polar, made.pins, made.footprint, made.symbol)
    if (
        made.kind == "D"
        and len(made.pins) == 2
        and not made.numbered
        and all(p.name for p in made.pins)
    ):
        made.numbered = "KiCad's rule that pad 1 is the cathode"
    have = {p.number for p in made.pins}
    if missing := sorted(have - set(pads)):
        raise ValueError(
            f"{made.footprint} has no pad {', '.join(missing[:6])}, but the part has such a pin"
        )
    extra = [n for n in pads if n not in have]
    made.pins += [
        Pin(number=n, name="", etype="free" if n in {"MP", "SH", "S"} else "unspecified")
        for n in extra
    ]


def _named(value: str, footprint: str | None) -> str | None:
    """The only library symbol of exactly this name that belongs to this footprint."""
    if not code_of(value):
        return None
    wanted = value.strip().lower()
    found = [
        h.source
        for h in search_symbols(value, 20)
        if h.name.lower() == wanted and is_for(h.source, footprint)
    ]
    return found[0] if len(found) == 1 else None


def search(query: str, limit: int = 12) -> list[Hit]:
    """Parts to choose from: the saved ones first, then symbols, then footprints."""
    feet = search_parts(query, 60)
    found = [
        Hit(source=h.source, about=h.description[:160], footprint=h.source, kind="project")
        for h in feet
        if h.kind == PROJECT
    ]
    found += [
        Hit(source=h.source, about=h.description[:160], footprint=h.footprint, kind="symbol")
        for h in search_symbols(query, limit)
    ]
    found += [
        Hit(source=h.source, about=h.description[:160], footprint=h.source, kind="footprint")
        for h in feet
        if h.kind == "kicad"
    ][:limit]
    return found[: 2 * limit]
