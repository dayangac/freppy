from __future__ import annotations

from pathlib import Path

from .nets import unescape_net
from .sexpr import Sexpr, atom, atoms, child, children, parse

# Alternate functions by pin number.
Alternates = dict[str, list[str]]


def _collect(symbols: dict[str, Sexpr], name: str) -> Alternates:
    """Alternates of a library symbol over all its units, in file order."""
    found: dict[str, dict[str, None]] = {}
    chain: list[str] = []
    while name in symbols and name not in chain:
        chain.append(name)
        parent = atom(symbols[name], "extends")
        library = name.partition(":")[0]
        name = parent if parent in symbols else f"{library}:{parent}"
    for owner in reversed(chain):
        for unit in (symbols[owner], *children(symbols[owner], "symbol")):
            for pin in children(unit, "pin"):
                names = (atoms(a)[0] for a in children(pin, "alternate") if atoms(a))
                known = found.setdefault(atom(pin, "number"), {})
                known.update(dict.fromkeys(unescape_net(n) for n in names if n))
    return {number: list(names) for number, names in found.items() if names}


def read_alternates(sheets: list[Path]) -> dict[str, Alternates]:
    """Alternates for each placed symbol, by the symbol's uuid."""
    placed: dict[str, Alternates] = {}
    for sheet in sheets:
        text = sheet.read_text(encoding="utf-8", errors="replace")
        # Most sheets have none, and parsing is the slow part.
        if "(alternate" not in text:
            continue
        root = parse(text)
        symbols = {
            atoms(s)[0]: s for s in children(child(root, "lib_symbols") or [], "symbol") if atoms(s)
        }
        known: dict[str, Alternates] = {}
        for symbol in children(root, "symbol"):
            name = atom(symbol, "lib_name") or atom(symbol, "lib_id")
            if name not in known:
                known[name] = _collect(symbols, name)
            if known[name]:
                placed[atom(symbol, "uuid")] = known[name]
    return placed
