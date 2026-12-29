from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ..checks.control import control_pins
from ..interfaces import Worker
from ..models import Cite, Design, Finding, Part, PartFacts, Severity
from . import fetch, prompts
from .core import Topic, dedupe, make_finding
from .evidence import Quote
from .facts import quote_on_page
from .slices import clean
from .sources import FOLDER, Sheet, design_folder, find_sheet, matters
from .worker import ask

log = logging.getLogger(__name__)

SHEET_SECONDS = 45
MAX_SHEETS = 40
MAX_NATIVE = 60
MAX_CONTROL = 30


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Where(_Reply):
    ref: str | None
    pin: str | None
    net: str | None


class BoardFinding(_Reply):
    topic: Topic
    severity: Severity
    title: str = Field(min_length=1, max_length=200)
    claim: str = Field(min_length=1, max_length=2000)
    locations: list[Where] = Field(min_length=1, max_length=40)
    quotes: list[Quote] = Field(max_length=12)
    confidence: float = Field(ge=0, le=1)


class BoardReply(_Reply):
    findings: list[BoardFinding] = Field(max_length=60)


def netlist(design: Design) -> str:
    lines = ["PARTS (each pin: number, name, type -> net)"]
    for part in sorted(design.parts, key=lambda p: p.ref):
        head = [part.ref, clean(part.value) or "(no value)"]
        if part.mpn and part.mpn != part.value:
            head.append(f"mpn={clean(part.mpn)}")
        if part.footprint:
            head.append(f"footprint={clean(part.footprint)}")
        if part.dnp:
            head.append("NOT FITTED")
        lines.append(" ".join(head))
        lines += [
            f"  {part.ref}.{p.number} {clean(p.name) or '-'} [{clean(p.etype)}] -> "
            f"{clean(p.net) if p.net else '(unconnected)'}"
            for p in part.pins
        ]
    names = {(p.ref, q.number): clean(q.name) for p in design.parts for q in p.pins}
    lines.append("NETS (every pin on each net)")
    for net in design.nets:
        pins = ", ".join(f"{n.ref}.{n.pin}({names.get((n.ref, n.pin)) or '-'})" for n in net.nodes)
        lines.append(f"{clean(net.name)}: {pins}")
    return "\n".join(lines)


def _native_text(found: list[Finding]) -> str:
    """KiCad's own results. Repeats of one kind say nothing new, so each is shown a few times."""
    shown: dict[str, int] = {}
    lines = []
    for f in sorted(found, key=lambda f: list(Severity).index(f.severity)):
        shown[f.rule] = shown.get(f.rule, 0) + 1
        if shown[f.rule] > 5 or len(lines) >= MAX_NATIVE:
            continue
        at = ", ".join(
            ".".join(x for x in (w.ref, w.pin) if x) or (w.net or "") for w in f.locations[:4]
        )
        lines.append(f"{f.severity} {f.rule}: {clean(f.title, 200)} {clean(at)}".strip())
    lines += [f"({n - 5} more of {rule})" for rule, n in shown.items() if n > 5]
    return "\n".join(lines) or "(none)"


def _control_text(design: Design, files: dict[str, str]) -> str:
    """Control pins on a rail, which are easy to pass over in a long netlist."""
    # Those that the name does not settle come first, in case the list is cut.
    pins = sorted(control_pins(design), key=lambda p: not p.unsettled)[:MAX_CONTROL]
    lines = [
        f"{clean(p.ref)}.{clean(p.pin)} {clean(p.name)} -> {clean(p.net)}: {p.kind.replace('_', ' ')}, "
        + (f"active {p.active}" if p.active else "active level not in the name")
        + (f", see {files[p.ref]}" if p.ref in files else ", no datasheet")
        for p in pins
    ]
    return prompts.CONTROL.format(pins=prompts.data("\n".join(lines), "design")) if lines else ""


async def _sheets(design: Design, cache: Path, shared: Path | None) -> dict[str, tuple[Sheet, str]]:
    """Datasheets by content hash, with the refs they belong to. Slow downloads are skipped."""
    root = design_folder(design)
    wanted: dict[tuple[str, str], list[Part]] = {}
    for part in sorted(filter(matters, design.parts), key=lambda p: -len(p.pins)):
        key = ((part.datasheet or "").strip(), part.mpn or part.value or part.ref)
        wanted.setdefault(key, []).append(part)
    refs = [", ".join(p.ref for p in parts[:8]) for parts in wanted.values()][:MAX_SHEETS]
    tasks = [
        asyncio.create_task(find_sheet(parts[0], root, cache, shared))
        for parts in list(wanted.values())[:MAX_SHEETS]
    ]
    if tasks:
        _, late = await asyncio.wait(tasks, timeout=SHEET_SECONDS)
        for task in late:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    found: dict[str, tuple[Sheet, str]] = {}
    for who, task in zip(refs, tasks, strict=True):
        if not task.cancelled() and task.exception() is None:
            digest = hashlib.sha256(task.result().content).hexdigest()
            old = found.get(digest)
            found[digest] = (task.result(), f"{old[1]}, {who}" if old else who)
    # A file that names no part can still hold what the reviewer needs.
    folder = root / FOLDER
    for file in sorted(folder.glob("*.pdf"))[:MAX_SHEETS] if folder.is_dir() else []:
        try:
            content = await fetch.load_pdf(f"{FOLDER}/{file.name}", [root], cache)
        except (fetch.DatasheetError, OSError):
            continue
        digest = hashlib.sha256(content).hexdigest()
        found.setdefault(digest, (Sheet(content, f"{FOLDER}/{file.name}", cache), ""))
    return found


async def _texts(
    sheets: dict[str, tuple[Sheet, str]], folder: Path
) -> tuple[list[Path], list[str], dict[str, tuple[str, dict[int, str]]], dict[str, str]]:
    files, listing, known, by_ref = [], [], {}, {}
    for sheet, refs in sheets.values():
        try:
            pages = await fetch.page_texts(sheet.content, sheet.store)
        except fetch.DatasheetError:
            continue
        first = refs.split(",")[0]
        stem = re.sub(r"[^A-Za-z0-9]+", "_", first or Path(sheet.source).stem)[:40]
        name = f"{stem}.txt"
        if name in known:
            name = f"{stem}_{len(known)}.txt"
        (folder / name).write_text(
            "\n".join(f"===== page {n} =====\n{text}" for n, text in pages.items())
        )
        files.append(folder / name)
        known[name] = (sheet.source, pages)
        by_ref |= dict.fromkeys(filter(None, refs.split(", ")), name)
        listing.append(f"{name}: {len(pages)} pages, {f'for {refs}' if refs else 'part unknown'}")
    return files, listing, known, by_ref


def _locate(quote: Quote, known: dict[str, tuple[str, dict[int, str]]]) -> tuple[str, int] | None:
    """Where the quote really is. A search result shows no page, so the page given is often wrong."""
    source, pages = known.get(Path(quote.file).name, ("", {}))
    near = sorted(pages, key=lambda n: (abs(n - quote.page), n))
    return next(((source, n) for n in near if quote_on_page(quote.text, pages[n])), None)


def _accept(
    design: Design, raw: BoardFinding, known: dict[str, tuple[str, dict[int, str]]]
) -> Finding | None:
    """Places that do not exist and quotes that are not in the datasheet are taken out."""
    cites = []
    for quote in raw.quotes:
        found = _locate(quote, known)
        if found:
            cites.append(Cite(source=found[0], page=found[1], quote=quote.text.strip()[:600]))
        else:
            log.info("%r: quote not found: %r", raw.title, quote.text[:80])
    places = []
    for w in raw.locations:
        ref, pin, net = w.ref or None, w.pin or None, w.net or None
        part = design.part(ref) if ref else None
        if part and pin and not part.pin(pin):
            # Connectors are often named by pin name.
            named = [p.number for p in part.pins if p.name == pin]
            pin = named[0] if len(named) == 1 else None
        net = net if net and design.net(net) else None
        if part or net:
            places.append((part.ref if part else None, pin if part else None, net))
    if not places:
        log.info("dropped %r: no such part or net", raw.title)
        return None
    return make_finding(design, raw, places, cites)


async def review(
    design: Design,
    facts: dict[str, PartFacts],
    worker: Worker,
    *,
    native: list[Finding] | None = None,
    cache: Path | None = None,
    shared: Path | None = None,
) -> list[Finding]:
    """One reader goes over the whole design with its datasheets at hand. `facts` may be empty."""
    with tempfile.TemporaryDirectory(prefix="review-") as tmp:
        folder = Path(tmp) / "files"
        folder.mkdir()
        sheets = await _sheets(design, cache or Path(tmp) / "cache", shared)
        files, listing, known, by_ref = await _texts(sheets, folder)
        prompt = prompts.BOARD_TASK.format(
            design=prompts.data(netlist(design), "design"),
            native=prompts.data(_native_text(native or []), "report"),
            sheets=prompts.data("\n".join(listing), "files") if listing else prompts.NO_SHEETS,
            control=_control_text(design, by_ref),
        )
        reply = await ask(
            worker,
            prompt,
            BoardReply,
            system=prompts.BOARD,
            files=files,
            label="review:board",
        )
    return dedupe([f for raw in reply.findings if (f := _accept(design, raw, known))])
