from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..ingest.nets import unescape_net
from ..models import Part


@dataclass(frozen=True)
class Functions:
    """Alternate functions by pin number. `library` names the KiCad symbol when they are not from
    the schematic's own symbol."""

    pins: dict[str, list[str]] = field(default_factory=dict)
    library: str = ""

    @property
    def origin(self) -> str:
        return f"installed KiCad library symbol {self.library}" if self.library else "symbol"


def _is_number(number: str, name: str) -> bool:
    """Whether an order code belongs to a library name such as STM32F103R_C-D-E_Tx."""
    if number.upper() == name.upper():
        return True
    if not name.endswith("x"):
        return False
    pattern = ""
    for piece in re.split(r"(_[A-Z0-9]+(?:-[A-Z0-9]+)+_)", name[:-1]):
        group = piece.strip("_").split("-")
        pattern += f"(?:{'|'.join(group)})" if len(group) > 1 else re.escape(piece)
    return bool(re.fullmatch(rf"{pattern}[A-Z0-9](?:TR)?", number, re.IGNORECASE))


def _sources(part: Part) -> Iterator[str]:
    # Imported here because the author package imports the checks.
    from ..author.symbols import search_symbols

    numbers = [(part.lib_id or "").rpartition(":")[2], part.mpn, part.value]
    seen = set()
    for number in dict.fromkeys(filter(None, numbers)):
        if len(number) < 6 or not re.search(r"\d", number):
            continue
        for hit in search_symbols(number[:9], 500):
            if hit.source not in seen and _is_number(number, hit.name):
                seen.add(hit.source)
                yield hit.source


def _match(part: Part, source: str) -> dict[str, list[str]] | None:
    """Alternates of the library symbol, if every pin has the same number and name."""
    from ..author.symbols import SymbolError, load_symbol

    try:
        theirs = {p.number: p.name for p in load_symbol(source).pins}
    except (SymbolError, OSError):
        return None
    if theirs.keys() != {p.number for p in part.pins}:
        return None
    found = {}
    for pin in part.pins:
        name = "" if pin.name == "~" else pin.name
        own = name.count("/") + 1
        # load_symbol joins the alternates to the pin name with slashes.
        parts = [unescape_net(x) or "" for x in theirs[pin.number].split("/")]
        if "/".join(parts[:own]) != name:
            return None
        if parts[own:]:
            found[pin.number] = parts[own:]
    return found


def drawn_functions(part: Part) -> Functions:
    """Alternates in the schematic symbol, or in KiCad's library symbol when it holds none."""
    own = {p.number: p.alternates for p in part.pins if p.alternates}
    if own or sum(p.etype == "bidirectional" for p in part.pins) < 4:
        return Functions(own)
    for source in _sources(part):
        if found := _match(part, source):
            return Functions(found, source)
    return Functions()
