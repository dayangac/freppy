from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal
from weakref import WeakValueDictionary

from pydantic import BaseModel, ConfigDict, Field

from ..checks.control import control_pins
from ..interfaces import Worker, WorkerError, WorkerResult
from ..models import Cite, Design, Finding, Limit, Part, PartFacts, PinFact
from . import drawing, packages, prompts, topics
from .fetch import DatasheetError, page_glyphs, page_texts, write_atomic
from .slices import clean
from .sources import (
    NOT_NEEDED,
    Sheet,
    design_folder,
    find_sheet,
    keep_notes,
    matters,
    most_useful_first,
)
from .worker import ask

log = logging.getLogger(__name__)

MAX_CHARS = 60_000
MAX_PAGE_CHARS = 9_000
SMALL_PDF_PAGES = 8

PIN_PAGES = (
    r"pin\s+(?:configurations?|functions?|descriptions?|assignments?|definitions?)"
    r"|pinout|terminal\s+functions|connection\s+diagram"
)
_CATEGORIES = {
    "pins": PIN_PAGES,
    "absolute": r"absolute\s+maximum",
    "recommended": r"recommended\s+operating|operating\s+conditions|electrical\s+characteristics",
    "thermal": r"thermal\s+(?:resistance|information|characteristics|data)|junction[\s-]+to[\s-]+ambient"
    r"|R?(?:θ|Θ)\s?JA|copper\s+area",
    "application": r"typical\s+application|application\s+(?:circuit|information|hints)"
    r"|power\s+supply\s+recommendations|layout\s+(?:guidelines|considerations|recommendations)"
    r"|decoupling|(?:bypass|input|output|load|bootstrap)\s+capacitors?|(?:inductor|crystal)\s+selection"
    r"|peripheral\s+schematics?|reference\s+(?:design|schematic)|(?:reset|RC\s+delay)\s+circuit"
    r"|should\s+be\s+placed|external\s+components?|capacitor\s+selection|strapping|boot\s+mode|must\s+be\s+connected"
    r"|do\s+not\s+(?:leave\s+)?float|pull-?up",
}
_ORDERING = r"ordering\s+information|orderable|package\s+(?:options?|information|marking)|device\s+(?:comparison|information)"
_PIN_CHARS = 90_000
MAX_TABLE_PAGES = 30
MAX_DRAWING_PAGES = 40
AT_ONCE = 4
# A chip costs about as much to read as the rest of a small review.
MAX_CONTROL_READS = 2
MANY_FAILED = 0.10
TOO_MANY_FAILED = 0.25
_PER_CATEGORY = {"pins": 4, "absolute": 2, "recommended": 3, "thermal": 2, "application": 11}


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CitedPin(_Reply):
    number: str
    name: str
    function: str
    requirement: str
    page: int
    quote: str


class CitedLimit(_Reply):
    parameter: str
    pin: str | None
    min: float | None
    typ: float | None
    max: float | None
    unit: str
    kind: Literal["absolute", "recommended", "typical"]
    page: int
    quote: str


class FactsReply(_Reply):
    matches: bool
    limits: list[CitedLimit] = Field(max_length=100)
    requirements: list[CitedPin] = Field(max_length=60)


class MoreReply(_Reply):
    requirements: list[CitedPin] = Field(max_length=30)


class PinRow(_Reply):
    numbers: list[str] = Field(min_length=1, max_length=120)
    name: str
    alternates: list[str] = Field(max_length=40)
    direction: Literal["input", "output", "bidirectional", "power", "passive", "nc"] | None
    function: str
    requirement: str
    page: int
    quote: str


class PackageConflict(_Reply):
    suffix: str
    ordered: str
    page: int
    quote: str


class PinTableReply(_Reply):
    matches: bool
    packages_seen: list[str] = Field(max_length=60)
    package: str | None
    why: str
    certain: bool
    alternates_complete: bool
    unsettled: list[str] = Field(max_length=400)
    conflict: PackageConflict | None
    rows: list[PinRow] = Field(max_length=400)


def _squash(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "").replace("\u2212", "-")
    # PDF text often splits words, so spaces are dropped except where they separate numbers.
    text = re.sub(r"(?<=[\d.])\s+(?=[\d.])", "\x00", text.strip())
    return re.sub(r"\s+", "", text)


def quote_on_page(quote: str, page_text: str) -> bool:
    needle = _squash(quote)
    return len(needle.replace("\x00", "")) >= 4 and needle in _squash(page_text)


def _numbers(text: str) -> set[float]:
    text = unicodedata.normalize("NFKC", text)
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?|\.\d+", text)}


def _no_new_numbers(demand: str, quote: str) -> bool:
    # Digits inside names such as TPS62160 or R2 are not values.
    return _numbers(re.sub(r"[A-Za-z_]+[\w.-]*", " ", demand)) <= _numbers(quote)


def _limit_ok(limit: CitedLimit) -> bool:
    values = [abs(v) for v in (limit.min, limit.typ, limit.max) if v is not None]
    found = _numbers(limit.quote)
    return bool(values) and all(any(abs(v - n) < 1e-9 for n in found) for v in values)


def _expand(numbers: list[str]) -> list[str]:
    """Single pin numbers from entries such as "3", "17-19" or "1, 4"."""
    out = []
    for text in re.split(r"\s*,\s*", ",".join(numbers).replace("\u2013", "-")):
        if m := re.fullmatch(r"(\d{1,3})\s*-\s*(\d{1,3})", text):
            out += [str(n) for n in range(int(m[1]), int(m[2]) + 1)]
        elif text.strip():
            out.append(text.strip())
    return out


_PAD = re.compile(
    r"(?:exposed|thermal|e|power)?[\s-]*(?:pad|paddle)|ep|dap|tab|-|\u2014", re.IGNORECASE
)


def _states_number(text: str, number: str) -> bool:
    text = text.replace("\u2013", "-")
    if re.search(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", text):
        return True
    ranges = re.findall(r"(?<!\d)(\d{1,3})\s*(?:-|to)\s*(\d{1,3})(?!\d)", text)
    return number.isdigit() and any(int(a) <= int(number) <= int(b) for a, b in ranges)


def _count(text: str, number: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9.]){re.escape(number)}(?![A-Za-z0-9.])", text))


def _names_in(row: PinRow) -> bool:
    quote = _squash(row.quote).lower()
    names = [row.name, *re.split(r"[/(),\s]+", row.name)]
    return any(n and _squash(n).lower() in quote for n in names)


def _row_states(row: PinRow, number: str, page_text: str) -> bool:
    """The name must be in the quote, and the number in it or in the cells just beside it."""
    if not _names_in(row):
        return False
    if _states_number(row.quote, number):
        return True
    page, quoted = " ".join(page_text.split()), " ".join(row.quote.split())
    at = page.find(quoted)
    return at >= 0 and _states_number(page[max(at - 40, 0) : at + len(quoted) + 40], number)


# What a row must say, apart from the pin's own name, to support a direction.
_DIRECTION = {
    "input": r"\bI\b(?!/O)|\bDI\b|\bAI\b|inputs?\b",
    "output": r"(?<!/)\bO\b|\bDO\b|\bAO\b|\bOD\b|outputs?\b|open[- ]drain|open[- ]collector",
    "bidirectional": r"\bI/?O(?:/\w+)*\b|bi-?directional|input\s*(?:/|and|or)\s*output",
    "power": r"\bP(?:WR|OWER)?\b|\bG(?:ND)?\b|\bS\b|supply|power|ground|input voltage",
    "passive": r"\bpassive\b|capacitor|resistor|crystal",
    "nc": r"\bN\.?C\b|no (?:internal )?connect|not (?:internally )?connected",
}


def _direction(row: PinRow, quote: str) -> str | None:
    """The row's direction if its text states one. The pin's own name does not count."""
    stated = quote.replace(row.name.strip(), " ", 1) if row.name.strip() else quote
    found = row.direction and re.search(_DIRECTION[row.direction], stated, re.IGNORECASE)
    return row.direction if found else None


_FUNCTION_COLUMN = re.compile(r"(?:alternate|additional)\s+functions?", re.IGNORECASE)


def _all_alternates(rows: list[PinRow], pages: dict[int, str]) -> list[str]:
    """Every alternate of a pin, or none: a partial list would look like a missing function."""
    out: list[str] = []
    for row in rows:
        page, quote = _squash(pages.get(row.page, "")), _squash(row.quote)
        at = page.find(quote)
        near = page[at : at + len(quote) + 300] if at >= 0 else ""
        listed = [a.strip() for a in row.alternates if a.strip()]
        if not all(_squash(a) in near for a in listed):
            return []
        out += listed
    return list(dict.fromkeys(out))


def _printed_row(name: str, number: str, page_text: str) -> str | None:
    """The one line that puts this name and number side by side, if there is exactly one."""
    n, k = re.escape(name.strip()), re.escape(number)
    pattern = rf"(?<![\w+-])(?:{n}\s+{k}|{k}\s+{n})(?![\w+-])"
    lines = [x.strip() for x in page_text.splitlines() if re.search(pattern, x)]
    return lines[0][:200] if len(lines) == 1 and name.strip() else None


_GROUND_PIN = re.compile(r"[ADPS]?GND[ADPS]?|V?SS[AD]?|VSS\w{0,3}", re.IGNORECASE)
_SUPPLY_PIN = re.compile(r"[ADP]?V(?:DD|CC|BAT)\w{0,4}|VREF\+?", re.IGNORECASE)
_NC_PIN = re.compile(r"N\.?/?C\.?|DNC|-|\u2014", re.IGNORECASE)


def _can_share(rows: list[PinRow]) -> bool:
    """Small packages bond several pads to one pin. A ground tied to a supply, or a pin that is
    both used and unconnected, means that columns were mixed up instead."""
    names = [r.name.strip() for r in rows]
    ground = any(_GROUND_PIN.fullmatch(n) for n in names)
    supply = any(_SUPPLY_PIN.fullmatch(n) for n in names)
    return not (ground and supply) and not any(_NC_PIN.fullmatch(n) for n in names)


def _shared(table: list[tuple[str, PinRow]], pages: dict[int, str]) -> list[tuple[str, PinRow]]:
    """One entry per pin. Rows for the same pin are joined if each states name and number itself."""
    rows: dict[str, list[PinRow]] = {}
    for number, row in table:
        if row not in rows.setdefault(number, []):
            rows[number].append(row)
    out = []
    for number, found in rows.items():
        if len(found) > 1:
            cited = all(
                quote_on_page(r.quote, pages.get(r.page, ""))
                and _names_in(r)
                and _states_number(r.quote, number)
                for r in found
            )
            if not (cited and _can_share(found)):
                raise ValueError(f"pin {number} is listed more than once")
        first = found[0]
        directions = {r.direction for r in found}
        out.append(
            (
                number,
                first.model_copy(
                    update={
                        "name": "/".join(dict.fromkeys(r.name.strip() for r in found)),
                        "direction": first.direction if len(directions) == 1 else None,
                    }
                ),
            )
        )
    return out


def _partly(kept: int, total: int) -> bool:
    """Whether enough rows failed to call the table partly verified. Raises ValueError if too
    many did."""
    failed = total - kept
    if failed > TOO_MANY_FAILED * total:
        raise ValueError(f"only {kept} of {total} rows have a quote with their name and number")
    return failed > MANY_FAILED * total


def pin_table(
    reply: PinTableReply, pages: dict[int, str], design: Design, part: Part, source: str
) -> tuple[str, list[PinFact], bool]:
    """The checked package name and pin table, and whether it is only partly verified. Raises
    ValueError if it cannot be trusted."""
    if not reply.certain or not reply.package:
        raise ValueError(f"package not settled: {clean(reply.why)}")
    fitted = packages.families(part.footprint or "")
    first = " ".join(pages.get(n, "") for n in range(1, 4))
    printed = packages.printed_families(reply.package, first)
    if fitted and printed and not fitted & printed:
        raise ValueError(f"table is for {reply.package!r}, but the footprint is {part.footprint!r}")

    table: list[tuple[str, PinRow]] = []
    for row in reply.rows:
        table += [("EP" if _PAD.fullmatch(n) else n, row) for n in _expand(row.numbers)]
    open_pins = set(_expand(reply.unsettled))
    if open_pins:
        # Both columns must show the number, or the row says nothing about the second one.
        twice = [(n, r) for n, r in table if n == "EP" or _count(r.quote, n) >= 2]
        open_pins |= {n for n, _ in table} - {n for n, _ in twice}
        table = [(n, r) for n, r in twice if n not in open_pins]
    rows = {number: [r for n, r in table if n == number] for number, _ in table}
    table = _shared(table, pages)
    numbers = [n for n, _ in table]
    plain = [n for n in [*numbers, *sorted(open_pins)] if n != "EP"]
    if len(open_pins) > len(numbers):
        raise ValueError("the two columns differ on most pins")
    allowed = packages.allowed_counts(design, part)
    if not allowed:
        # Nothing states the size, so the numbering itself must have no holes.
        digits = sorted(int(n) for n in plain if n.isdigit())
        if not plain or (len(digits) == len(plain) and digits != list(range(1, len(plain) + 1))):
            raise ValueError("the pin numbers have gaps")
    elif len(plain) not in allowed:
        size = min(allowed)
        missing = size - len(plain)
        # Some tables skip an NC pin. The gap is tolerable only if all else fits, and stays a gap.
        in_range = all(n.isdigit() and 1 <= int(n) <= size for n in plain)
        if not (fitted & printed and in_range and 0 < missing <= max(1, size // 10)):
            raise ValueError(f"{len(plain)} pins listed, but the package has {size}")
        log.info("%s: the datasheet table lacks %d of %d pins", part.ref, missing, size)

    facts = []
    # A column for them settles it; the model's own answer varied between runs.
    cited_pages = " ".join(pages.get(p, "") for p in {r.page for r in reply.rows})
    complete = reply.alternates_complete or bool(_FUNCTION_COLUMN.search(cited_pages))
    for number, row in table:
        text = pages.get(row.page, "")
        is_pad = number == "EP"
        quote: str | None = row.quote.strip()
        if not quote_on_page(row.quote, text) or not (is_pad or _row_states(row, number, text)):
            quote = _printed_row(row.name, number, text)
        if quote is None:
            log.info("%s: dropped pin %s, not supported by %r", part.ref, number, row.quote[:120])
            continue
        facts.append(
            PinFact(
                number=number,
                name=clean(row.name).replace("\u2013", "-").replace("\u2212", "-"),
                function=row.function,
                direction=_direction(row, quote),
                alternates=_all_alternates(rows[number], pages) if complete else [],
                requirement=row.requirement if _supported(row.requirement, quote) else "",
                cite=Cite(source=source, page=row.page, quote=quote),
            )
        )
    partly = _partly(len(facts), len(table))
    name = clean(reply.package)
    if fitted & printed:
        # The same package by the footprint's name, so checks need not know that SOT25 is SOT-23-5.
        name = _outline(part)
    return name, facts, partly


def _outline(part: Part) -> str:
    return clean((part.footprint or "").rsplit(":", 1)[-1].split("_")[0])


def _drawing_pages(pages: dict[int, str], pins: int, fitted: set[str]) -> list[int]:
    out = []
    for number, text in pages.items():
        if not packages.families(text) & fitted or is_contents(text):
            continue
        printed = {int(n) for n in re.findall(r"\b\d{1,3}\b", text)}
        numbered = len(printed & set(range(1, pins + 1))) >= pins / 2
        if numbered or re.search(_CATEGORIES["pins"], text, re.IGNORECASE):
            out.append(number)
    return out


async def _drawn_pins(
    content: bytes, pages: dict[int, str], design: Design, part: Part, source: str
) -> tuple[str, list[PinFact], bool]:
    """The pin table read from the pinout drawing by position, without the model. Raises
    ValueError if the drawing is not clear."""
    fitted = packages.families(part.footprint or "")
    sizes = sorted(n for n in packages.allowed_counts(design, part) if n % 2 == 0)
    if not fitted or not sizes:
        raise ValueError("the footprint does not name a package and size")
    likely = _drawing_pages(pages, sizes[0], fitted)
    # A page left unread could hold a different pinout for the same package.
    if not 0 < len(likely) <= MAX_DRAWING_PAGES:
        raise ValueError(f"{len(likely)} pages could hold the drawing")
    glyphs = await page_glyphs(content, likely)
    page, drawn = drawing.read(glyphs, sizes[0], fitted)
    facts = []
    for number, text in sorted(drawn.items()):
        if named := drawing.split_name(text):
            facts.append(
                PinFact(
                    number=str(number),
                    name=clean(named[0]).replace("\u2013", "-").replace("\u2212", "-"),
                    function=named[1],
                    cite=Cite(source=source, page=page, quote=text),
                )
            )
    return _outline(part), facts, _partly(len(facts), sizes[0])


def _supported(demand: str, quote: str) -> bool:
    """A cited demand may paraphrase its quote, but not add numbers or change the subject."""
    words = set(re.findall(r"[a-z]{4,}", demand.lower()))
    said = quote.lower()
    return _no_new_numbers(demand, quote) and 2 * sum(w in said for w in words) >= len(words)


_DEMAND = re.compile(
    r"\b(?:must|shall|should|requires?|required|recommend\w*|connect(?:s|ed\s+to)?|tied?|place[ds]?|add"
    r"|do not|cannot|never|need\w*|minimum|maximum|at least|at most|pull(?:ed)?[- ]?(?:up|down))\b",
    re.IGNORECASE,
)


# A part in a circuit drawing, such as "C1 22uF".
_PRINTED_VALUE = re.compile(r"(?:[CRL]\d{1,3}\s+\d+(?:\.\d+)?\s*[pnuµμmkKM]?(?:F|H|Ω|ohm)\s*)+")


def _demand(item: CitedPin, page_text: str) -> tuple[str, str] | None:
    """A demand and a quote that carries its numbers. A quote that is too short grows by whole
    lines. If that fails, the datasheet's own words replace the demand, when they state one."""
    quote = item.quote.strip()
    if _no_new_numbers(item.requirement, quote):
        return item.requirement, quote
    lines = [x.strip() for x in page_text.splitlines() if x.strip()]
    for size in range(1, 7):
        for start in range(max(len(lines) - size + 1, 0)):
            block = " ".join(lines[start : start + size])
            if _squash(quote) in _squash(block) and _no_new_numbers(item.requirement, block):
                return item.requirement, block[:600]
    if _PRINTED_VALUE.fullmatch(quote):
        return f"The datasheet's circuit shows {' '.join(quote.split())}", quote
    return (quote, quote) if _DEMAND.search(quote) else None


def check_reply(
    reply: FactsReply,
    pages: dict[int, str],
    known: set[str],
    pins: list[PinFact],
    mpn: str,
    source: str,
    fitted: frozenset[str] | set[str] = frozenset(),
) -> tuple[list[Limit], list[PinFact]]:
    """Keep only the facts whose quote is on the cited page and supports the value. Without a
    settled pin table `known` is empty, and facts lose their pin number. A demand belongs to the
    pin it names, since the number in the reply changed between runs."""

    def cite(item: CitedPin | CitedLimit, supported: bool) -> Cite | None:
        if not supported:
            why = "the quote does not support it"
        elif not quote_on_page(item.quote, pages.get(item.page, "")):
            why = f"the quote is not on page {item.page}"
        else:
            return Cite(source=source, page=item.page, quote=item.quote.strip())
        log.info("%s: dropped a fact, %s: %r", mpn, why, item.quote[:120])
        return None

    def pins_of(number: str | None) -> list[str] | None:
        """The pins a fact names, [""] for none, or None if one does not exist."""
        found = _expand([number or ""])
        if not known or not found:
            return [""]
        return found if set(found) <= known else None

    def other_package(limit: CitedLimit) -> bool:
        """Whether a thermal figure stands in the row of a package that is not fitted."""
        named = packages.families(limit.quote) if "/W" in limit.unit.upper() else set()
        return bool(fitted and named and not fitted & named)

    requirements = []
    for p in reply.requirements:
        numbers, stated = pins_of(p.number), _demand(p, pages.get(p.page, ""))
        if not p.requirement.strip() or not (c := cite(p, bool(numbers and stated))):
            continue
        need, c.quote = stated
        numbers = topics.pins_named(p.name, need, pins, numbers) or [""]
        requirements += [
            PinFact(number=n, name=p.name, function=p.function, requirement=need, cite=c)
            for n in numbers
        ]
    limits = [
        Limit(
            parameter=x.parameter,
            pin=number or None,
            min=x.min,
            typ=x.typ,
            max=x.max,
            unit=x.unit,
            kind=x.kind,
            cite=c.model_copy(),
        )
        for x in reply.limits
        if (c := cite(x, pins_of(x.pin) is not None and _limit_ok(x) and not other_package(x)))
        for number in pins_of(x.pin) or []
    ]
    return limits, requirements


def is_contents(text: str) -> bool:
    return len(re.findall(r"(?:\.\s?){5,}", text)) >= 5


def _rank(
    pages: dict[int, str], pattern: str, names: set[str] | None = None, footprint: str = ""
) -> list[int]:
    fitted = packages.families(footprint)
    scores = {}
    for number, text in pages.items():
        hits = len(re.findall(pattern, text, re.IGNORECASE))
        if not hits or is_contents(text):
            continue
        heading = re.search(rf"^[\s\d.]*(?:{pattern})", text, re.IGNORECASE | re.MULTILINE)
        scores[number] = min(hits, 5) + (4 if heading else 0)
        if names:
            scores[number] += 8 * sum(n in text for n in names) / len(names)
        # One datasheet often has a pin table per package.
        if fitted & packages.families(text):
            scores[number] += 5
    return sorted(scores, key=lambda n: (-scores[n], n))


def _fit(pages: dict[int, str], order: list[int], budget: int) -> list[int]:
    chosen, size = [], 0
    for number in dict.fromkeys(order):
        text = pages.get(number, "")
        length = min(len(text), MAX_PAGE_CHARS)
        if text.strip() and size + length <= budget:
            chosen.append(number)
            size += length
    return sorted(chosen)


_PORT = re.compile(
    r"\b(?:P[A-K]\d{1,2}|R[A-K]\d{1,2}|P\d{1,2}(?:[._]\d{1,2}|\[\d{1,2}\])|GPIO\d{1,2})(?!\d)"
)
_PIN_TYPE = re.compile(r"\bI/O|\bIO\b")


def _port_table(pages: dict[int, str]) -> list[int]:
    """The longest run of pages with rows of port pins and their type: a controller's pin table.
    Pinout drawings and alternate-function tables have the names but not the types."""
    runs: list[tuple[int, list[int]]] = []
    for number in sorted(pages):
        text = pages[number]
        rows = min(len(set(_PORT.findall(text))), len(_PIN_TYPE.findall(text)))
        if rows < 4:
            continue
        if runs and number - runs[-1][1][-1] <= 2:
            total, run = runs[-1]
            runs[-1] = (total + rows, [*run, *range(run[-1] + 1, number + 1)])
        else:
            runs.append((rows, [number]))
    if not runs:
        return []
    best = max(runs, key=lambda x: x[0])[1][:MAX_TABLE_PAGES]
    # The first and last page of a table can hold only a few rows.
    return [best[0] - 1, *best, best[-1] + 1]


def choose_pin_pages(pages: dict[int, str], part: Part) -> list[int]:
    """Pin tables with the pages they run on to, plus page 1 and the ordering information."""
    names = {p.name for p in part.pins if len(p.name) > 1}
    found = _rank(pages, _CATEGORIES["pins"], names, part.footprint or "")
    table = _port_table(pages)
    order = [1, *table]
    # Other parts have short tables, found by their headings.
    for start in found[:1] if table else found[:2]:
        order += [start, start + 1]
        number = start + 1
        while not table and number in found and number < start + 10:
            number += 1
            order.append(number)
    order += _rank(pages, _ORDERING)[:2] + ([] if table else found[2:5])
    return _fit(pages, order, _PIN_CHARS)


def choose_pages(pages: dict[int, str], part: Part) -> list[int]:
    if len(pages) <= SMALL_PDF_PAGES and sum(map(len, pages.values())) <= MAX_CHARS:
        return [n for n, t in pages.items() if t.strip()]
    names = {p.name for p in part.pins if len(p.name) > 1}
    ranked = {
        category: _rank(pages, pattern, names if category == "pins" else None)[
            : _PER_CATEGORY[category]
        ]
        for category, pattern in _CATEGORIES.items()
    }
    # Page 1 carries the part description; tables tend to run on to the next page.
    order = [1]
    for category in ("pins", "absolute", "recommended"):
        for number in ranked[category][:1]:
            order += [number, number + 1]
    for i in range(max(_PER_CATEGORY.values())):
        order += [found[i] for found in ranked.values() if i < len(found)]
    return _fit(pages, order, MAX_CHARS)


def _sheet(pages: dict[int, str], chosen: list[int]) -> str:
    return "\n".join(prompts.data(pages[n][:MAX_PAGE_CHARS], "datasheet", page=n) for n in chosen)


def _about(part: Part, mpn: str) -> str:
    # The symbol's pin names stay out: the model could copy a wrong symbol back as fact.
    text = (
        f"{clean(mpn)} (value {clean(part.value)}, footprint {clean(part.footprint or 'unknown')})"
    )
    return prompts.data(text, "design")


def _conflict(
    reply: PinTableReply, pages: dict[int, str], part: Part
) -> dict[str, str | int] | None:
    """The part number orders another package than the footprint, if the datasheet says so."""
    c = reply.conflict
    if not c:
        return None
    fitted, ordered = (packages.families(t) for t in (part.footprint or "", c.ordered))
    name = re.sub(r"[^A-Z0-9]", "", f"{part.mpn or ''} {part.value}".upper())
    suffix = re.sub(r"[^A-Z0-9]", "", c.suffix.upper())
    if (
        not fitted
        or not ordered
        or fitted & ordered
        or not suffix
        or suffix not in name
        or not quote_on_page(c.quote, pages.get(c.page, ""))
    ):
        log.info("%s: package conflict not supported: %r", part.ref, c.quote[:120])
        return None
    return {"ordered": clean(c.ordered), "suffix": suffix, "page": c.page, "quote": c.quote[:400]}


async def _pin_table(
    design: Design,
    part: Part,
    mpn: str,
    sheet: Sheet,
    pages: dict[int, str],
    worker: Worker,
) -> tuple[str | None, list[PinFact], bool, str, dict | None]:
    prompt = prompts.PINS_TASK.format(
        part=_about(part, mpn), pages=_sheet(pages, choose_pin_pages(pages, part))
    )
    problem = ""
    for attempt in range(2):
        retry = prompts.PINS_RETRY.format(error=problem) if problem else ""
        reply = await ask(
            worker, prompt + retry, PinTableReply, system=prompts.FACTS, label=f"pins:{part.ref}"
        )
        if not reply.matches:
            raise DatasheetError("the datasheet does not cover this part")
        conflict = _conflict(reply, pages, part)
        if conflict:
            # The pins of either package would be the wrong ones to compare with.
            return (
                None,
                [],
                False,
                "the part number and the footprint name different packages",
                conflict,
            )
        try:
            return *pin_table(reply, pages, design, part, sheet.source), "", None
        except ValueError as e:
            problem = str(e)
        if attempt == 0:
            try:
                drawn = await _drawn_pins(sheet.content, pages, design, part, sheet.source)
                return *drawn, "", None
            except (ValueError, DatasheetError) as e:
                log.info("%s: no pinout from a drawing: %s", part.ref, e)
        if not reply.certain:
            break
    log.warning("%s: pin table left out: %s", part.ref, problem)
    return None, [], False, problem, None


def _for_part(facts: PartFacts, design: Design, part: Part, mpn: str, source: str) -> PartFacts:
    """Shared facts, worded for this design: its source, package name and exposed pad number."""
    facts = facts.model_copy(deep=True)
    facts.source, facts.mpn = source, mpn
    items = (*facts.pins, *facts.limits, *facts.requirements)
    for item in items:
        if item.cite:
            item.cite.source = source
    footprint = part.footprint or ""
    if facts.package and packages.families(footprint) & packages.families(facts.package):
        facts.package = clean(footprint.rsplit(":", 1)[-1].split("_")[0])
    # KiCad numbers an exposed pad one above the last lead; other symbols use their own label.
    listed = {p.number for p in facts.pins}
    allowed = packages.allowed_counts(design, part)
    after = str((min(allowed) if allowed else len(listed - {"EP"})) + 1)
    spare = [p.number for p in part.pins if p.number not in listed]
    pad = after if after in spare else spare[0] if len(spare) == 1 else "EP"
    for item in facts.pins + facts.requirements:
        if item.number == "EP":
            item.number = pad
    for limit in facts.limits:
        if limit.pin == "EP":
            limit.pin = pad
    return facts


def _cache_file(cache: Path, digest: str, mpn: str, design: Design, part: Part) -> Path:
    # The part number stays in the key: one datasheet can hold variants with different pinouts.
    key = [
        prompts.FACTS_VERSION,
        digest,
        re.sub(r"[^A-Z0-9]", "", mpn.upper()),
        sorted(packages.families(part.footprint or "")),
        sorted(packages.allowed_counts(design, part)),
    ]
    return cache / "facts" / f"{hashlib.sha256(json.dumps(key).encode()).hexdigest()}.json"


def _load(stored: Path) -> tuple[PartFacts, str, dict | None] | None:
    if not stored.is_file():
        return None
    try:
        saved = json.loads(stored.read_bytes())
        return PartFacts.model_validate(saved["facts"]), str(saved["note"]), saved["conflict"]
    except (ValueError, KeyError, TypeError):
        log.warning("ignoring a damaged cache entry: %s", stored.name)
        return None


_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


async def _part_facts(
    design: Design,
    part: Part,
    purse: Purse,
    cache: Path,
    shared: Path | None,
    decided: list[asyncio.Event],
    read: bool,
) -> tuple[PartFacts, str, dict | None]:
    """The facts, why the pin table is missing if it is, and any package conflict. `decided` holds
    an event for each more useful part and, last, this one: set once it has or needs no money.
    Without `read`, only facts that are already in the cache are given."""
    sheet = await find_sheet(part, design_folder(design), cache, shared, read)
    cache = sheet.store
    mpn = part.mpn or part.value or part.ref
    digest = hashlib.sha256(sheet.content).hexdigest()
    stored = _cache_file(cache, digest, mpn, design, part)
    if not read:
        if (found := _load(stored)) is None:
            raise DatasheetError(NOT_NEEDED)
        return _worded(found, design, part, mpn, sheet)
    # Two designs may ask for the same chip at once; the second waits and reads the result.
    lock = _locks.setdefault(str(stored), asyncio.Lock())
    # Before the lock, or two parts with one datasheet could wait for each other.
    for event in decided[:-1]:
        await event.wait()
    async with lock:
        found = _load(stored)
        if found is None:
            pages = await page_texts(sheet.content, cache)
            with purse.reserve(len(part.pins)):
                decided[-1].set()
                *found, complete = await _extract(design, part, mpn, sheet, pages, purse)
            # A partial result is useful now, but must not hide the missing half later.
            if complete:
                saved = {"facts": found[0].model_dump(mode="json"), "note": found[1]}
                saved["conflict"] = found[2]
                write_atomic(stored, json.dumps(saved).encode())
    return _worded(found, design, part, mpn, sheet)


def _worded(
    found: tuple[PartFacts, str, dict | None], design: Design, part: Part, mpn: str, sheet: Sheet
) -> tuple[PartFacts, str, dict | None]:
    facts, note, conflict = found
    if conflict:
        conflict = conflict | {"source": sheet.source}
    return _for_part(facts, design, part, mpn, sheet.source), note, conflict


async def _surroundings(
    part: Part, mpn: str, source: str, pages: dict[int, str], pins: list[PinFact], worker: Worker
) -> tuple[list[Limit], list[PinFact], bool]:
    """Limits and requirements, and whether every call for them succeeded."""
    listed = "\n".join(f"{p.number} {clean(p.name)}" for p in pins)
    listed = prompts.data(listed, "datasheet") if pins else prompts.NO_PINS
    chosen = choose_pages(pages, part)
    reply = await ask(
        worker,
        prompts.FACTS_TASK.format(part=_about(part, mpn), pins=listed, pages=_sheet(pages, chosen)),
        FactsReply,
        system=prompts.FACTS,
        label=f"facts:{part.ref}",
    )
    if not reply.matches and not pins:
        raise DatasheetError("the datasheet does not cover this part")
    known = {p.number for p in pins}
    if known:
        # Pins the table did not yield are still real.
        known |= {
            str(n) for n in range(1, max((int(k) for k in known if k.isdigit()), default=0) + 1)
        }
    fitted = packages.families(part.footprint or "")
    limits, needs = check_reply(reply, pages, known, pins, mpn, source, fitted)
    if not reply.matches or not (missing := topics.missed(pages, chosen, needs)):
        return limits, needs, True
    log.info("%s: asking again about %s", part.ref, "; ".join(missing))
    # The rarest topics first, so that a common word cannot crowd them out.
    order = [n for where in sorted(missing.values(), key=len) for n in where[:2]]
    again = sorted(list(dict.fromkeys(order))[: topics.MAX_PAGES])
    try:
        more = await ask(
            worker,
            prompts.MORE_TASK.format(
                part=_about(part, mpn),
                pins=listed,
                topics="\n".join(f"- {t}" for t in missing),
                pages=_sheet(pages, again),
            ),
            MoreReply,
            system=prompts.FACTS,
            label=f"more:{part.ref}",
        )
    except WorkerError as e:
        log.warning("%s: no second look at the requirements: %s", part.ref, e)
        return limits, needs, False
    extra = FactsReply(matches=True, limits=[], requirements=more.requirements)
    seen = {(n.number, _squash(n.cite.quote)) for n in needs if n.cite}
    for need in check_reply(extra, pages, known, pins, mpn, source)[1]:
        key = (need.number, _squash(need.cite.quote) if need.cite else "")
        if key not in seen:
            seen.add(key)
            needs.append(need)
    return limits, needs, True


async def _extract(
    design: Design,
    part: Part,
    mpn: str,
    sheet: Sheet,
    pages: dict[int, str],
    worker: Worker,
) -> tuple[PartFacts, str, dict | None, bool]:
    complete, source = True, sheet.source
    package, pins, partly, note, conflict = None, [], False, "", None
    try:
        package, pins, partly, note, conflict = await _pin_table(
            design, part, mpn, sheet, pages, worker
        )
    except WorkerError as e:
        log.warning("%s: no pin table: %s", part.ref, e)
        note, complete = "the model call failed", False
    limits, requirements = [], []
    try:
        limits, requirements, answered = await _surroundings(part, mpn, source, pages, pins, worker)
        complete = complete and answered
    except WorkerError as e:
        if not pins:
            raise
        log.warning("%s: no limits or requirements: %s", part.ref, e)
        complete = False
    if not (pins or limits or requirements or conflict):
        raise DatasheetError("no fact survived the citation check")
    facts = PartFacts(
        mpn=mpn,
        package=package,
        pins=pins,
        partly_verified=partly,
        limits=limits,
        requirements=requirements,
        source=source,
    )
    return facts, note, conflict, complete


class NoBudget(DatasheetError):
    pass


class Purse:
    """A worker that adds up its own cost and starts no part it probably cannot pay for."""

    def __init__(self, worker: Worker, budget_usd: float | None) -> None:
        self._worker = worker
        self._left = math.inf if budget_usd is None else budget_usd

    @contextmanager
    def reserve(self, pins: int) -> Iterator[None]:
        # Measured: about the same for a transceiver and a controller with 144 pins.
        likely = 0.15 + 0.0005 * pins
        if likely > self._left:
            raise NoBudget("not read, because the budget for datasheets was used up")
        self._left -= likely
        try:
            yield
        finally:
            self._left += likely

    async def run(self, prompt: str, schema: dict[str, Any], **options: Any) -> WorkerResult:
        try:
            result = await self._worker.run(prompt, schema, **options)
        except WorkerError as e:
            if spent := getattr(e, "usage", None):
                self._left -= spent.cost_usd
            raise
        self._left -= result.usage.cost_usd
        return result


async def gather_facts(
    design: Design,
    worker: Worker,
    cache: Path,
    *,
    shared: Path | None = None,
    claims: list[Finding] | None = None,
    budget_usd: float | None = None,
) -> dict[str, PartFacts]:
    """Facts by ref. With `claims`, only the parts that those findings name are read, and a few
    whose control pin sits on a rail with an unclear active level. Without it, every chip. Facts
    that are already in the cache are given for all parts."""
    cache, purse = Path(cache), Purse(worker, budget_usd)
    groups: dict[tuple[str, ...], list[Part]] = {}
    named = {x.ref for f in claims or [] for x in f.locations}
    ranked = most_useful_first(list(filter(matters, design.parts)))
    unsettled = {p.ref for p in control_pins(design) if p.unsettled}
    for part in sorted(ranked, key=lambda p: (p.ref not in named, p.ref not in unsettled)):
        name = part.mpn or part.value or part.ref
        key = ((part.datasheet or "").strip(), name, part.footprint or "")
        groups.setdefault(key, []).append(part)
    turn = asyncio.Semaphore(AT_ONCE)
    decided = [asyncio.Event() for _ in groups]
    wanted = [any(p.ref in named for p in parts) for parts in groups.values()]
    control = [
        i
        for i, parts in enumerate(groups.values())
        if not wanted[i] and any(p.ref in unsettled for p in parts)
    ]
    for i in control[:MAX_CONTROL_READS]:
        wanted[i] = True

    async def one(place: int, parts: list[Part]) -> tuple[PartFacts | None, str, dict | None]:
        # Units of the same part may use different pins, so the fullest symbol is asked for.
        lead = max(parts, key=lambda p: len(p.pins))
        read = claims is None or wanted[place]
        async with turn:
            try:
                order = decided[: place + 1]
                return await _part_facts(design, lead, purse, cache, shared, order, read)
            except (DatasheetError, WorkerError, OSError) as e:
                if not read:
                    return None, NOT_NEEDED, None
                log.warning("%s: no datasheet facts: %s", lead.ref, e)
                return None, str(e), None
            finally:
                decided[place].set()

    results = await asyncio.gather(*(one(i, parts) for i, parts in enumerate(groups.values())))
    found: dict[str, PartFacts] = {}
    kept: dict[str, dict] = {}
    for parts, (facts, note, conflict) in zip(groups.values(), results, strict=True):
        for part in parts:
            if facts:
                found[part.ref] = facts.model_copy(deep=True)
            if note or conflict:
                kept[part.ref] = {"note": clean(note, 300), "conflict": conflict}
    keep_notes(design, kept, cache)
    return found
