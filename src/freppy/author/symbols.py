from __future__ import annotations

import contextlib
import os
import re
import sys
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from pydantic import Field

from ..ingest.errors import IngestError
from ..ingest.kicad_cli import app_folder
from ..ingest.sexpr import atom, atoms, children, parse
from ..models import Model

_START = re.compile(r'^(?:\t|  )\(symbol "((?:[^"\\]|\\.)+)"', re.MULTILINE)
_EXTENDS = re.compile(r'\(extends "((?:[^"\\]|\\.)+)"\)')
_PROPERTY = re.compile(
    r'\(property "(Footprint|Datasheet|Description|ki_description|ki_keywords|ki_fp_filters)" '
    r'"((?:[^"\\]|\\.)*)"'
)
_WORD = re.compile(r"[a-z0-9.+]+")
_HEAD = 6000


class SymbolHit(Model):
    """One symbol found in the installed libraries. Pass `source` to `load_symbol`."""

    source: str
    name: str
    description: str = ""
    footprint: str = ""


class SymbolPin(Model):
    number: str
    name: str = ""
    etype: str = "unspecified"


class Symbol(Model):
    source: str
    name: str
    description: str = ""
    datasheet: str = ""
    footprint: str = ""
    pins: list[SymbolPin] = Field(default_factory=list)


class SymbolError(ValueError):
    pass


def symbol_dirs() -> list[Path]:
    found = [
        Path(v) for k, v in sorted(os.environ.items(), reverse=True)
        if re.fullmatch(r"KICAD\d*_SYMBOL_DIR|FREPPY_SYMBOLS", k) and v
    ]  # fmt: skip
    if sys.platform == "darwin":
        found.append(app_folder() / "SharedSupport/symbols")
    elif sys.platform == "win32":
        base = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "KiCad"
        found += [base / v / "share/kicad/symbols" for v in ("11.0", "10.0", "9.0", "8.0", "7.0")]
    else:
        found += [Path("/usr/share/kicad/symbols"), Path("/usr/local/share/kicad/symbols")]
    return [p for p in dict.fromkeys(found) if p.is_dir()]


def _starts(text: str) -> Iterator[re.Match[str]]:
    """Same as `_START.finditer`, which is slow because it tries every character."""
    at = -1
    while (at := text.find('(symbol "', at + 1)) > 0:
        indent = at - 1 if text[at - 1] == "\t" else max(at - 2, 0)
        if match := _START.match(text, indent):
            yield match


@lru_cache(maxsize=2)
def _index(files: tuple[tuple[Path, int], ...]) -> dict[str, tuple[Path, int, int, dict]]:
    found = {}
    for path, _ in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        starts = list(_starts(text))
        for n, match in enumerate(starts):
            end = starts[n + 1].start() if n + 1 < len(starts) else len(text)
            head = text[match.start() : min(end, match.start() + _HEAD)]
            info = {k: v for k, v in _PROPERTY.findall(head)}
            if parent := _EXTENDS.search(head[:400]):
                info["extends"] = parent[1]
            found.setdefault(f"{path.stem}:{match[1]}", (path, match.start(), end, info))
    return found


def _files() -> tuple[tuple[Path, int], ...]:
    files = [p for root in symbol_dirs() for p in sorted(root.glob("*.kicad_sym"))]
    return tuple((p, p.stat().st_mtime_ns) for p in files)


def _symbols() -> dict[str, tuple[Path, int, int, dict]]:
    return _index(_files())


def _describe(info: dict) -> str:
    return info.get("Description") or info.get("ki_description") or ""


def search_symbols(query: str, limit: int = 8) -> list[SymbolHit]:
    """Best matches first. Every word that is missing counts against a symbol."""
    words = list(dict.fromkeys(_WORD.findall(query.lower()[:200])))[:12]
    ranked = []
    for source, (_, _, _, info) in _symbols().items() if words and limit > 0 else ():
        library, _, name = source.lower().partition(":")
        text = f"{_describe(info)} {info.get('ki_keywords', '')}".lower()
        score = 0.0
        for word in words:
            if word == name:
                score += 8
            elif name.startswith(word) and len(word) > 2:
                score += 6
            elif word in name and len(word) > 2:
                score += 3
            elif len(word) > 5 and len(name) > 4 and word.startswith(name):
                score += 5
            elif re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text):
                score += 1.5
            elif word in library or word in text:
                score += 0.7
            else:
                score -= 1
        if score > 0:
            ranked.append((-score, len(name), source, info))
    ranked.sort(key=lambda r: r[:3])
    return [
        SymbolHit(
            source=source,
            name=source.partition(":")[2],
            description=_describe(info)[:200],
            footprint=info.get("Footprint", "")[:120],
        )
        for _, _, source, info in ranked[:limit]
    ]


def _owner(source: str, table: dict) -> str:
    """The symbol whose drawing and pins this one uses."""
    if source not in table:
        raise SymbolError(f"no symbol {source[:120]!r} in the installed libraries")
    library = source.partition(":")[0]
    owner, seen = source, set()
    while parent := table[owner][3].get("extends"):
        seen.add(owner)
        owner = f"{library}:{parent}"
        if owner in seen or owner not in table:
            raise SymbolError(f"{source}: its parent symbol {parent[:80]!r} is missing")
    return owner


def sources() -> dict[str, str]:
    """Every symbol that can be loaded, with the symbol that holds its drawing."""
    return _owners(_files())


@lru_cache(maxsize=2)
def _owners(files: tuple[tuple[Path, int], ...]) -> dict[str, str]:
    table, found = _index(files), {}
    for source in table:
        with contextlib.suppress(SymbolError):
            found[source] = _owner(source, table)
    return found


def blocks_of(library: str, like: str) -> list[str]:
    """Symbols of a library that hold a drawing with as many pins as this one."""
    table = _symbols()

    def pins(source: str) -> int:
        path, start, end, _ = table[source]
        return _text(path, path.stat().st_mtime_ns).count("(pin ", start, end)

    held = {o for s, o in sources().items() if s.startswith(f"{library}:")}
    return sorted(o for o in held if o != like and pins(o) == pins(like))


def describe_symbol(source: str) -> str:
    return _describe(_symbols()[source][3])


def parse_symbol(source: str):
    table = _symbols()
    path, start, end, _ = table[_owner(source, table)]
    try:
        return _parse_block(_text(path, path.stat().st_mtime_ns)[start:end].rstrip())
    except (IngestError, IndexError) as e:
        raise SymbolError(f"{source}: {e}") from None


@lru_cache(maxsize=4)
def _text(path: Path, _changed: int) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def load_symbol(source: str) -> Symbol:
    root = parse_symbol(source)
    info, name = _symbols()[source][3], source.partition(":")[2]
    pins: dict[str, SymbolPin] = {}
    for unit in children(root, "symbol"):
        # The last number is the body style; style 2 repeats the pins of style 1.
        if len(unit) > 1 and isinstance(unit[1], str) and unit[1].endswith("_2"):
            continue
        for pin in children(unit, "pin"):
            number = atom(pin, "number")
            kind = (atoms(pin) or ["unspecified"])[0]
            label = atom(pin, "name")
            others = [atoms(a)[0] for a in children(pin, "alternate") if atoms(a)]
            extra = [o for o in others if o not in label.split("/")]
            if label not in ("", "~") and extra:
                label = "/".join([label, *extra])
            if number:
                pins.setdefault(
                    number,
                    SymbolPin(number=number, name="" if label == "~" else label, etype=kind),
                )
    return Symbol(
        source=source,
        name=name,
        description=_describe(info),
        datasheet=info.get("Datasheet", ""),
        footprint=info.get("Footprint", ""),
        pins=list(pins.values()),
    )


def _parse_block(text: str):
    """The last symbol of a file is followed by the library's own closing bracket."""
    try:
        return parse(text)
    except IngestError:
        return parse(text[: text.rstrip().rfind(")")])


__all__ = ["Symbol", "SymbolError", "SymbolHit", "SymbolPin", "load_symbol", "search_symbols"]
