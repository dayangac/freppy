from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from ..models import Cite, Design, Finding, Location, Part, PartFacts
from . import fetch
from .fetch import DatasheetError
from .slices import clean, prefix

log = logging.getLogger(__name__)

FOLDER = "datasheets"
# Passives, connectors, switches and mechanical parts: their datasheets rarely affect a review.
TRIVIAL = {
    "R", "C", "L", "FB", "RN", "J", "P", "CN", "X", "JP", "SB", "SW", "S", "BT", "F",
    "TP", "H", "MH", "FID", "MP", "LOGO", "G", "NT", "KIT",
}  # fmt: skip
# Prefixes shared by parts with different pinouts.
_FAMILY_ONLY = {"ESP32", "STM32", "ATSAM"}
MAX_FOLDER_FILES = 500
MAX_LINKS = 5
FIRST_PAGES = 3
_MPN_FIELDS = re.compile(
    r"mpn|(?:manufacturer|mfr|mfg)[ ._]*(?:part|p/?n).*|part[ ._]*number", re.IGNORECASE
)
_VALUE = re.compile(
    r"\d+(?:\.\d+)?(?:[munpkKMGR]?(?:Hz|F|H|V|A|W|R|ohm)|[kKMR]\d*|mm|MIL)", re.IGNORECASE
)
_PACKAGE = re.compile(
    r"(?:SOT|SC|TO|SOD|SO|SOIC|[TMVH]*SSOP|MSOP|[A-Z]*QF[NP]|[A-Z]*DFN|[A-Z]*SON|[A-Z]*DIP|LED|DO|SMA"
    r"|[A-Z]*BGA|WLCSP)\d*(?:X\d+)?",
    re.IGNORECASE,
)
_OTHER_DOCUMENT = re.compile(
    r"schematic|(?<![a-z])sch(?![a-z])|errata|user.?(?:guide|manual)|application.?note|app.?note"
    r"|certificat|rohs|reach|(?<![a-z])pcn(?![a-z])|brochure|flyer|catalog|layout|gerber"
    r"|drawing|dimension|selection.?guide|quick.?start|shipment|packag|handling|report",
    re.IGNORECASE,
)


def _key(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _is_part_number(token: str) -> bool:
    return (
        len(_key(token)) >= 5
        and bool(re.search(r"[A-Za-z]", token) and re.search(r"\d", token))
        and not _VALUE.fullmatch(token)
        and not _PACKAGE.fullmatch(_key(token))
    )


def _stem(url: str) -> str:
    return re.sub(
        r"\.pdf$",
        "",
        unquote(urlsplit(url).path).rstrip("/").rsplit("/", 1)[-1],
        flags=re.IGNORECASE,
    )


def part_names(part: Part) -> list[str]:
    """Names this part's datasheet should carry, the most specific source first."""
    found = [part.mpn or ""]
    found += [v for k, v in part.fields.items() if _MPN_FIELDS.fullmatch(k.strip())]
    # Libraries write "Module_XIAO-ESP32C3" or "LED_ADDR_Worldsemi_WS2812B" as the value.
    found += re.split(r"[_\s,;()]+", part.value)
    link = part.datasheet or ""
    if link.lower().split("?")[0].endswith(".pdf"):
        found += re.split(r"[_\s,;()]+", _stem(link))
    names = [n.strip() for n in found if _is_part_number(n.strip())]
    return list(dict.fromkeys(names))


def _variants(name: str) -> list[str]:
    """The name and shorter forms without package and reel suffixes, longest first."""
    pieces = [_key(p) for p in re.split(r"[-/ .+]+", name) if _key(p)]
    heads = ["".join(pieces[:n]) for n in range(len(pieces), 0, -1)]
    out = [h for i, h in enumerate(heads) if i == 0 or len(h) >= 5 and h not in _FAMILY_ONLY]
    first = pieces[0] if pieces else ""
    for cut in range(1, 5):
        short, rest = first[:-cut], first[-cut:]
        mixed = re.search(r"[A-Z]", short) and re.search(r"\d", short)
        # Never cut inside a number: TPS6216 is not TPS62160.
        inside = short[-1:].isdigit() and rest[:1].isdigit()
        if len(short) >= 5 and mixed and not inside and short not in _FAMILY_ONLY:
            out.append(short)
    return list(dict.fromkeys(out))


def names_part(text: str, part: Part) -> bool:
    haystack = _key(text)
    return any(v in haystack for name in part_names(part) for v in _variants(name))


_CHAPTERS = (
    r"absolute\s+maximum|maximum\s+ratings",
    r"(?:electrical|dc|static)\s+(?:characteristics|specifications?)",
    r"recommended\s+operating|operating\s+(?:conditions|range)",
    (
        r"pin(?:out|s)?[\s-]+(?:description|configuration|function|definition|assignment|out)"
        r"|terminal\s+functions"
    ),
)


def is_datasheet(pages: dict[int, str]) -> bool:
    """Reports and packaging sheets name the part too, but lack a datasheet's chapters."""
    text = " ".join(pages.values())
    return sum(bool(re.search(c, text, re.IGNORECASE)) for c in _CHAPTERS) >= 2


async def _covers(content: bytes, part: Part, cache: Path) -> bool:
    pages = await fetch.page_texts(content, cache)
    return names_part(" ".join(t for n, t in pages.items() if n <= FIRST_PAGES), part)


def design_folder(design: Design) -> Path:
    source = Path(design.source).expanduser().resolve()
    return source if source.is_dir() else source.parent


@dataclass
class Sheet:
    content: bytes
    source: str
    # Where anything read from it is kept.
    store: Path


async def _from_folder(part: Part, root: Path, cache: Path) -> tuple[Sheet | None, str]:
    folder = root / FOLDER
    if not folder.is_dir():
        return None, ""
    files = [f for f in sorted(folder.iterdir()) if f.suffix.lower() == ".pdf"]
    wanted = [v for name in part_names(part) for v in _variants(name)]
    ranked = []
    for file in files[:MAX_FOLDER_FILES]:
        stem = _key(file.stem)
        hits = [len(v) for v in wanted if v in stem]
        if hits:
            ranked.append((-max(hits), len(stem), file.name))
    problem = ""
    for _, _, name in sorted(ranked)[:MAX_LINKS]:
        source = f"{FOLDER}/{name}"
        try:
            content = await fetch.load_pdf(source, [root], cache)
            if await _covers(content, part, cache):
                return Sheet(content, source, cache), ""
            problem = f"{source} does not name the part on its first {FIRST_PAGES} pages"
        except (DatasheetError, OSError) as e:
            problem = f"{source}: {e}"
    return None, problem


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[list[str]] = []
        self._open = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        if tag == "a":
            self._open = bool(given.get("href"))
            if self._open:
                self.found.append([given["href"] or "", given.get("title") or ""])
        elif tag in ("iframe", "embed", "object") and (
            url := given.get("src") or given.get("data")
        ):
            self.found.append([url, ""])

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._open = False

    def handle_data(self, data: str) -> None:
        if self._open:
            self.found[-1][1] += f" {data}"


def site(host: str) -> str:
    """The registrable part of a host name, good enough to compare two hosts."""
    labels = host.lower().rstrip(".").split(".")
    shared = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in {
        "co", "com", "net", "org", "ac", "gov", "edu",
    }  # fmt: skip
    return ".".join(labels[-3:] if shared else labels[-2:])


def pdf_links(html: str, base: str, part: Part) -> list[str]:
    """Links on the page's own site that clearly lead to this part's datasheet, best first."""
    parser = _Links()
    parser.feed(html)
    wanted = [v for name in part_names(part) for v in _variants(name)]
    ranked: dict[str, int] = {}
    for href, text in parser.found:
        try:
            url = urljoin(base, href.strip())
            parts = urlsplit(url)
            host = parts.hostname or ""
        except ValueError:
            continue
        about = f"{unquote(parts.path)} {text}"
        is_sheet = bool(re.search(r"data\s*-?_?sheet", about, re.IGNORECASE))
        is_pdf = parts.path.lower().endswith(".pdf") or bool(
            re.search(r"\bpdf\b", text, re.IGNORECASE)
        )
        named = any(v in _key(about) for v in wanted)
        if (
            parts.scheme not in ("http", "https")
            or site(host) != site(urlsplit(base).hostname or "")
            or _OTHER_DOCUMENT.search(about)
            or not (is_pdf or is_sheet)
            or not (named or is_sheet)
        ):
            continue
        url = url.partition("#")[0]
        ranked[url] = max(ranked.get(url, 0), 4 * named + 2 * is_sheet + is_pdf)
    return sorted(ranked, key=lambda u: -ranked[u])[:MAX_LINKS]


async def _from_link(part: Part, link: str, cache: Path) -> Sheet:
    remembered = cache / "links" / f"{hashlib.sha256(link.encode()).hexdigest()}.json"
    for url in (link, _recall(remembered)):
        content = fetch.cached_pdf(url, cache) if url else None
        if content and (url == link or await _covers(content, part, cache)):
            return Sheet(content, url, cache)
    content, final = await fetch.get(link)
    if fetch.is_pdf(content):
        fetch.keep_pdf(link, content, cache)
        return Sheet(content, link, cache)
    html = content[:5_000_000].decode("utf-8", errors="replace")
    if len(html) < 2000 and re.search(
        r"reject|denied|forbidden|captcha|robot", html, re.IGNORECASE
    ):
        raise DatasheetError("the site refuses automated downloads")
    links = pdf_links(html, final, part)
    if not links:
        raise DatasheetError("the link is a web page without a clear datasheet PDF")
    problem = ""
    for url in links:
        try:
            content = fetch.cached_pdf(url, cache) or (await fetch.get(url))[0]
            if not fetch.is_pdf(content):
                problem = "the PDF link on the page did not return a PDF"
            elif not is_datasheet(await fetch.page_texts(content, cache)):
                problem = (
                    f"the PDF linked from the page ({clean(_stem(url), 60)}) is not a datasheet"
                )
            elif await _covers(content, part, cache):
                fetch.keep_pdf(url, content, cache)
                fetch.write_atomic(remembered, json.dumps(url).encode())
                log.info("%s: using %s, linked from %s", part.ref, url, link)
                return Sheet(content, url, cache)
            else:
                problem = (
                    f"the PDF linked from the page ({clean(_stem(url), 60)}) is for another part"
                )
        except DatasheetError as e:
            problem = f"the PDF link on the page failed: {e}"
    raise DatasheetError(problem)


def _recall(path: Path) -> str | None:
    try:
        url = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return url if isinstance(url, str) else None


def matters(part: Part) -> bool:
    return not part.dnp and len(part.pins) > 1 and prefix(part.ref) not in TRIVIAL


async def find_sheet(part: Part, root: Path, cache: Path, shared: Path | None = None) -> Sheet:
    """A PDF the user put in `datasheets/`, or else the one the design links to. Only what comes
    from a public link goes into `shared`; a local file may be private."""
    sheet, problem = await _from_folder(part, root, cache)
    if sheet:
        return sheet
    link = (part.datasheet or "").strip()
    try:
        if link in ("", "~"):
            raise DatasheetError("the design has no datasheet link for it")
        if "://" in link and not link.startswith("file://"):
            return await _from_link(part, link, shared or cache)
        return Sheet(await fetch.load_pdf(link, [root, cache], cache), link, cache)
    except DatasheetError as e:
        raise DatasheetError(f"{problem}; {e}" if problem else str(e)) from None


def file_to_add(part: Part) -> str | None:
    names = part_names(part)
    return f"{FOLDER}/{re.sub(r'[^A-Za-z0-9._+-]+', '-', names[0])}.pdf" if names else None


NOT_NEEDED = "not read: no claim or check needed it"
_BUS = re.compile(
    r"(?:^|[^A-Z])(?:U?S?ART\d*_)?(?:TXD?|RXD?|SDA|SCL|MOSI|MISO|SDI|SDO|SCLK|SCK|CAN_?[HL]|D[+-]|USB_?D[PM])"
    r"\d*(?:$|[^A-Z])",
    re.IGNORECASE,
)
_REGULATOR = re.compile(r"FB|ADJ|VFB|SW|LX|VOUT|VREG|BOOT|BST", re.IGNORECASE)


def needed(parts: list[Part], claims: list[Finding]) -> list[Part]:
    """Parts named in claims, then regulators and parts on buses. The cheapest tables come first."""
    named = {x.ref for f in claims for x in f.locations if x.ref}

    def tier(part: Part) -> int:
        if part.ref in named:
            return 0
        if len(part.pins) >= 3 and any(_REGULATOR.fullmatch(p.name.strip()) for p in part.pins):
            return 1
        on_bus = sum(bool(_BUS.search(p.name) or _BUS.search(p.net or "")) for p in part.pins)
        return 2 if on_bus and len(part.pins) >= 4 else 3

    ranked = sorted(parts, key=lambda p: (tier(p), len(p.pins), p.ref))
    return [p for p in ranked if tier(p) < 3]


def _notes_file(design: Design, cache: Path) -> Path:
    return cache / "notes" / f"{hashlib.sha256(design.source.encode()).hexdigest()}.json"


def keep_notes(design: Design, notes: dict[str, dict], cache: Path) -> None:
    fetch.write_atomic(_notes_file(design, cache), json.dumps(notes).encode())


def _label(part: Part) -> str:
    name = clean(part.mpn or part.value, 60)
    return f"{part.ref} ({name})" if name else part.ref


def _kept(design: Design, cache: Path) -> dict[str, dict]:
    try:
        saved = json.loads(_notes_file(design, Path(cache)).read_bytes())
        return {ref: x for ref, x in saved.items() if isinstance(x, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def facts_findings(design: Design, cache: Path) -> list[Finding]:
    """Contradictions that reading the datasheets turned up: a footprint of another package than
    the one the part number orders."""
    out = []
    for ref, saved in _kept(design, cache).items():
        part, c = design.part(ref), saved.get("conflict")
        if not part or not c:
            continue
        footprint = clean((part.footprint or "").rsplit(":", 1)[-1])
        at = part.placement
        out.append(
            Finding(
                id=f"review-package-{hashlib.sha256(f'{ref}|{footprint}'.encode()).hexdigest()[:10]}",
                rule="review.footprint",
                severity="error",
                title=f"{ref} is a {c['ordered']} part on the footprint {footprint}",
                detail=(
                    f"The suffix {c['suffix']} in {_label(part)} orders the {c['ordered']} package, "
                    f"but the footprint is {footprint}. The part will not fit its pads."
                ),
                locations=[Location(ref=ref, x=at.x if at else None, y=at.y if at else None)],
                evidence=[
                    Cite(source="design", quote=f"{ref}: {clean(part.value)} {footprint}"),
                    Cite(source=c["source"], page=c["page"], quote=c["quote"]),
                ],
                confidence=0.9,
                origin="review",
            )
        )
    return out


def facts_notes(design: Design, facts: dict[str, PartFacts], cache: Path) -> list[str]:
    """What was not checked for lack of datasheet facts, and what to do about it. The parts that
    matter most come first."""
    reasons = {ref: x.get("note") for ref, x in _kept(design, cache).items()}

    def rank(part: Part) -> tuple[bool, int, str]:
        return (
            prefix(part.ref) not in {"U", "IC", "M", "A"} and len(part.pins) < 5,
            -len(part.pins),
            part.ref,
        )

    missing: dict[tuple[str, str], list[Part]] = {}
    pinouts, skipped = [], []
    for part in sorted(filter(matters, design.parts), key=rank):
        found = facts.get(part.ref)
        reason = str(reasons.get(part.ref) or "")
        if reason == NOT_NEEDED:
            skipped.append(_label(part))
            continue
        if found is None:
            if reason.startswith("not read"):
                advice = "Raise the budget to read it"
            elif file := file_to_add(part):
                advice = f"Add its datasheet as {file} next to the design"
            else:
                advice = f"Its value does not name a part: set the MPN field, then add {FOLDER}/<MPN>.pdf"
            missing.setdefault((reason, advice), []).append(part)
            continue
        listed = {p.number for p in found.pins}
        if found.partly_verified:
            pinouts.append(
                f"{_label(part)}: the datasheet's pin table was only partly verified, so a pinout "
                "finding on this part is at most a warning"
            )
        if not listed:
            why = f": {reason}" if reason else ""
            pinouts.append(f"{_label(part)}: pinout not checked against the datasheet{why}")
        elif gaps := [p.number for p in part.pins if p.number not in listed]:
            shown = ", ".join(gaps[:20]) + (f" and {len(gaps) - 20} more" if gaps[20:] else "")
            pinouts.append(
                f"{_label(part)}: pin {shown} not checked, because the datasheet table as read "
                "does not settle it"
            )
    out = []
    for (reason, advice), parts in missing.items():
        who = ", ".join(_label(p) for p in parts[:8])
        more = f" and {len(parts) - 8} more" if parts[8:] else ""
        out.append(f"{who}{more}: no datasheet facts{f' ({reason})' if reason else ''}. {advice}.")
    if skipped:
        more = f" and {len(skipped) - 12} more" if skipped[12:] else ""
        pinouts.append(
            f"{', '.join(skipped[:12])}{more}: datasheet facts not read, because no claim or code "
            "check needed them"
        )
    return out + pinouts
