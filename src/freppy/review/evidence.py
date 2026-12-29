from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from ..checks.control import control_kind
from ..checks.names import is_ground_pin, is_power_pin
from ..models import Cite, Design, Finding, Part, PartFacts, Pin
from . import fetch, prompts
from .facts import MAX_PAGE_CHARS, PIN_PAGES, is_contents, quote_on_page
from .slices import clean
from .sources import design_folder, file_to_add, find_sheet, matters

log = logging.getLogger(__name__)

MAX_PAGES = 4
MAX_CHARS = 30_000

# What a datasheet calls the pin when it does not use its name.
_FUNCTION = {
    "output_enable": r"output\s+(?:\w+\s+)?enable",
    "enable": r"(?:chip\s+)?enable\s+(?:pin|input)|enable\s+control",
    "shutdown": r"shut-?\s*down|power-?\s*down",
    "reset": r"\breset\b",
    "standby": r"stand-?by|sleep",
    "mode": r"mode\s+(?:pin|select\w*)",
    "boot": r"boot\s+(?:pin|mode|select\w*)",
    "chip_select": r"chip\s+select|slave\s+select",
}


class Quote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str
    page: int
    text: str


@dataclass
class Sheets:
    """Datasheet pages by ref, as the source and the text of each page."""

    pages: dict[str, tuple[str, dict[int, str]]] = field(default_factory=dict)


async def load(
    design: Design,
    facts: dict[str, PartFacts],
    findings: list[Finding],
    cache: Path,
    shared: Path | None,
) -> Sheets:
    """What is at hand for the chips that the findings name. Nothing is downloaded."""
    found = Sheets()
    for ref in dict.fromkeys(p.ref for f in findings for p in chips(design, f)):
        part = design.part(ref)
        try:
            sheet = await find_sheet(part, design_folder(design), cache, shared, download=False)
            found.pages[ref] = sheet.source, await fetch.page_texts(sheet.content, sheet.store)
        except (fetch.DatasheetError, OSError):
            if ref in facts and (read := _cited(facts[ref])):
                found.pages[ref] = facts[ref].source, read
    return found


def _cited(facts: PartFacts) -> dict[int, str]:
    """The quotes behind facts, by page. Code found them on that page when it read the sheet."""
    pages: dict[int, str] = {}
    for item in (*facts.pins, *facts.limits, *facts.requirements):
        if item.cite and item.cite.page and item.cite.quote not in pages.get(item.cite.page, ""):
            pages[item.cite.page] = f"{pages.get(item.cite.page, '')}\n{item.cite.quote}".strip()
    return pages


def _text(finding: Finding) -> str:
    return f"{finding.title}\n{finding.detail}"


def chips(design: Design, finding: Finding) -> list[Part]:
    """Chips the finding is about: those at its locations, and those it names with a pin."""
    at = dict.fromkeys(x.ref for x in finding.locations if x.ref)
    named = [p.ref for p in design.parts if p.ref not in at and matters(p) and _in_text(p, finding)]
    return [p for r in [*at, *named] if (p := design.part(r)) and matters(p)]


def _in_text(part: Part, finding: Finding) -> list[Pin]:
    ref = re.escape(part.ref)
    said = set(re.findall(rf"(?<!\w){ref}(?:\.|\s+pin\s+)(\w+)", _text(finding)))
    return [p for p in part.pins if p.number in said]


def questioned(part: Part, finding: Finding) -> list[Pin]:
    at = {x.pin for x in finding.locations if x.ref == part.ref and x.pin}
    pins = [p for p in part.pins if p.number in at] or _in_text(part, finding)
    signals = [p for p in pins if not (is_power_pin(p.name) or is_ground_pin(p.name))]
    # "OEB is tied to VDD" is about OEB, and every datasheet page speaks of VDD.
    return signals or pins


def _names(name: str) -> list[str]:
    plain = re.sub(r"[~{}\[\]#*]|\\", "", name)
    return [t for t in re.split(r"[/\s,()|]+", plain) if len(t) > 1 and re.search(r"[A-Za-z]", t)]


def _pattern(pins: list[Pin], facts: PartFacts | None) -> str:
    """How a datasheet may refer to these pins: by name, by number or by function."""
    numbers = {p.number for p in pins}
    read = [p.name for p in facts.pins if p.number in numbers] if facts else []
    names = {n for name in [*(p.name for p in pins), *read] for n in _names(name)}
    # Datasheets print VFB or V_FB for the level on FB.
    found = [rf"(?<![A-Za-z0-9])(?:V_?)?{re.escape(n)}(?![A-Za-z0-9])" for n in sorted(names)]
    found += [rf"\bpin\s+{re.escape(n)}\b" for n in sorted(numbers)]
    kinds = {k[0] for p in pins if (k := control_kind(p.name))}
    found += [_FUNCTION[k] for k in sorted(kinds)]
    return "|".join(found)


_BARRED = re.compile(r"(?<!\w)(?:[A-Z][A-Z0-9_]*#|~\{?[A-Z][A-Z0-9_]*\}?)")


def _search(
    pins: list[Pin], facts: PartFacts | None, pages: dict[int, str], finding: Finding
) -> tuple[str, set[int]]:
    """The pattern for these pins and the pages where it counts. A symbol often names a pin
    otherwise than the datasheet; then the claim's own name or the row with the number is used."""
    if not pins:
        return "", set()
    pattern = _pattern(pins, facts)
    if any(re.search(pattern, t, re.IGNORECASE) for t in pages.values()):
        return pattern, set(pages)
    said = {n for x in _BARRED.findall(_text(finding)) for n in _names(x)}
    named = "|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in sorted(said))
    if named and any(re.search(named, t) for t in pages.values()):
        return named, set(pages)
    rows = "|".join(rf"(?<![\w.]){re.escape(p.number)}(?![\w.])" for p in pins)
    tables = {n for n, t in pages.items() if re.search(PIN_PAGES, t, re.IGNORECASE)}
    return rows, tables


_VALUE = re.compile(r"(\d+(?:\.\d+)?)\s*([mkMnpuµμ]?(?:V|A|W|F|H|Hz|Ω|ohms?))(?![A-Za-z])")
_VALUE_RULES = {f"review.{t}" for t in ("value", "voltage_limit", "logic_level", "current")}


def _values(text: str) -> set[tuple[float, str]]:
    return {(float(n), re.sub("[µμ]", "u", unit)) for n, unit in _VALUE.findall(text)}


def _value_in_question(finding: Finding) -> set[tuple[float, str]]:
    if finding.rule not in _VALUE_RULES:
        return set()
    # Every datasheet names the voltage of a common rail.
    rails = {v for x in finding.locations if x.net for v in _values(x.net)}
    return _values(_text(finding)) - rails


_LEVEL = re.compile(
    r"\b(?:low|high|ground(?:ed)?|gnd|v(?:dd|cc|ss|in)\w*|supply|float\w*|open|unconnected"
    r"|pull\w*|tied?|connect\w*|logic|asserted|active)\b|=\s*[01]\b",
    re.IGNORECASE,
)


_DEMAND = re.compile(r"\b(?:must|should|connect\w*|tied?|float\w*|unused|pull\w*)\b", re.IGNORECASE)


def _bears_on(
    quote: Quote, part: Part, facts: PartFacts | None, finding: Finding, pages: dict[int, str]
) -> bool:
    """Whether a quote names the pin, its function or the value in question and says something
    about it. Whether it supports the claim is left to the verifier."""
    if _values(quote.text) & _value_in_question(finding):
        return True
    pins = questioned(part, finding)
    pattern, where = _search(pins, facts, pages, finding)
    if quote.page not in where or not re.search(pattern, quote.text, re.IGNORECASE):
        return False
    rest = re.sub(pattern, " ", quote.text, flags=re.IGNORECASE)
    if any(control_kind(p.name) for p in pins) and not _LEVEL.search(rest):
        return False
    return len(re.findall(r"[A-Za-z]{3,}", rest)) >= 2


def _file(ref: str) -> str:
    return f"{re.sub(r'[^A-Za-z0-9]+', '_', ref)[:40]}.txt"


def _line_score(line: str, pin: Pin) -> int:
    """A row of the pin table and a sentence about a level or a connection say the most."""
    row = re.search(rf"(?<![\w.]){re.escape(pin.number)}(?![\w.])", line)
    return 1 + 2 * bool(row) + 2 * bool(_LEVEL.search(line)) + 3 * bool(_DEMAND.search(line))


def _choose(
    pages: dict[int, str], part: Part, facts: PartFacts | None, finding: Finding, source: str
) -> list[int]:
    """The pages that say most about the pins in question, after those the claim cites."""
    order = [c.page for c in finding.evidence if c.source == source and c.page in pages]
    pins = questioned(part, finding)
    values = _value_in_question(finding)
    looks = [(pin, *_search([pin], facts, pages, finding)) for pin in pins]
    scores = {}
    for number, text in pages.items():
        if is_contents(text):
            continue
        lines = [
            _line_score(line, pin)
            for pin, pattern, where in looks
            if number in where
            for line in text.splitlines()
            if re.search(pattern, line, re.IGNORECASE)
        ]
        stated = len(_values(text) & values)
        if lines or stated:
            table = bool(re.search(PIN_PAGES, text, re.IGNORECASE))
            # The best line counts most, or timing pages that repeat a name would win.
            best = 3 * max(lines, default=0) + min(len(lines), 5)
            scores[number] = best + 5 * table + 4 * stated
    if not scores:
        return []
    order += sorted(scores, key=lambda n: (-scores[n], n))
    return list(dict.fromkeys(order))[:MAX_PAGES]


@dataclass(frozen=True)
class Page:
    ref: str
    number: int
    text: str


def pages_for(
    design: Design, facts: dict[str, PartFacts], finding: Finding, sheets: Sheets
) -> list[Page]:
    """The datasheet pages that speak of the pins or values in question, chip by chip."""
    out = []
    for part in chips(design, finding):
        if part.ref in sheets.pages:
            source, pages = sheets.pages[part.ref]
            for number in _choose(pages, part, facts.get(part.ref), finding, source):
                out.append(Page(part.ref, number, pages[number][:MAX_PAGE_CHARS]))
    return out


def render_pages(
    design: Design, findings: list[Finding], pages: list[list[Page]], sheets: Sheets
) -> str:
    """The pages of several claims, the best of each first, and the chips without a datasheet."""
    blocks, seen, size = [], set(), 0
    for page in (p for best in zip_longest(*pages) for p in best if p):
        # Two chips of one kind share a datasheet.
        if page.text in seen or size + len(page.text) > MAX_CHARS:
            continue
        seen.add(page.text)
        size += len(page.text)
        blocks.append(prompts.data(page.text, "datasheet", file=_file(page.ref), page=page.number))
    missing = dict.fromkeys(
        clean(f"{p.ref} ({p.mpn or p.value})", 80)
        for f in findings
        for p in chips(design, f)
        if p.ref not in sheets.pages
    )
    if missing:
        blocks.append(prompts.NO_PAGES.format(parts=prompts.data(", ".join(missing), "design")))
    return "\n".join(blocks)


def check_quotes(
    design: Design,
    facts: dict[str, PartFacts],
    finding: Finding,
    quotes: list[Quote],
    sheets: Sheets,
) -> tuple[list[Cite], list[str]]:
    """The quotes that hold and bear on the claim, and why each other one was dropped."""
    kept, dropped = [], []
    about = {_file(p.ref): p for p in chips(design, finding)}
    for quote in quotes:
        name = Path(quote.file).name
        part = about.get(name) or about.get(_file(name))
        short = clean(quote.text, 80)
        if part is None or part.ref not in sheets.pages:
            why = "is not from the datasheet of a part in this finding"
        else:
            source, pages = sheets.pages[part.ref]
            if not quote_on_page(quote.text, pages.get(quote.page, "")):
                why = f"is not on page {quote.page} of the datasheet of {part.ref}"
            elif not _bears_on(quote, part, facts.get(part.ref), finding, pages):
                why = "does not say anything about the pin or value in question"
            else:
                text = quote.text.strip()[:600]
                kept.append(Cite(source=source, page=quote.page, quote=text))
                continue
        log.info("%s: dropped a quote, it %s: %r", finding.id, why, short)
        dropped.append(f'Dropped the quote "{short}": it {why}.')
    return [c for i, c in enumerate(kept) if c not in kept[:i]], dropped


def files_to_add(design: Design, finding: Finding, sheets: Sheets) -> list[str]:
    missing = [p for p in chips(design, finding) if p.ref not in sheets.pages]
    return list(dict.fromkeys(filter(None, map(file_to_add, missing))))
