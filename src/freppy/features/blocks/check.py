from __future__ import annotations

import asyncio
import gzip
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path

from ...author import Toolkit, relayout
from ...author.ampacity import net_amps
from ...author.heat import heat_findings
from ...author.plan import netlist_design
from ...engine.cache import user_cache
from ...machine import get_machine
from ...models import Design, Severity
from ...parts.quotes import printed_on
from ...review.facts import quote_on_page
from ...review.fetch import DatasheetError, load_pdf, page_texts
from .expand import expand, number, plain, settle
from .formulas import is_standard
from .library import RECORDS, BlockError, CheckLine, Record, digest
from .model import Block
from .parts import real_parts
from .solo import solo_plan

FABS = ("jlcpcb-2layer", "oshpark-2layer", "pcbway-2layer")
TRIES = 12
# How much more than the circuit asks of it a part must take.
MARGIN = {"volts": 1.0, "amps": 1.0, "saturation": 1.2, "watts": 2.0}
CERAMIC = 1.5
# Largest ceramic capacitance in F that is easy to buy, by case size and up to a rating in V.
CERAMICS = {
    "0402": ((10, 10e-6), (16, 1e-6), (25, 1e-6), (50, 100e-9)),
    "0603": ((10, 10e-6), (16, 4.7e-6), (25, 4.7e-6), (50, 1e-6)),
    "0805": ((10, 22e-6), (25, 22e-6), (50, 4.7e-6)),
    "1206": ((10, 100e-6), (25, 22e-6), (50, 10e-6)),
    "1210": ((10, 100e-6), (25, 47e-6), (50, 22e-6)),
}
_SIZE = re.compile(r"_(0402|0603|0805|1206|1210)_")


def _line(check: str, faults: list[str], good: str = "") -> CheckLine:
    if faults:
        return CheckLine(check=check, result="failed", detail="; ".join(faults)[:900])
    return CheckLine(check=check, result="passed", detail=good)


def check_pins(block: Block, toolkit: Toolkit) -> CheckLine:
    try:
        parts = real_parts(expand(block, "B1", {}, set()), toolkit)
    except BlockError as e:
        return _line("pins", [str(e)])
    return _line("pins", [], f"{len(parts)} parts, {sum(len(p.numbers) for p in parts)} pads")


def check_cover(block: Block) -> CheckLine:
    """Every part, voltage and current rests on a document or on a reason of our own."""
    told = {a for f in (*block.facts, *block.choices) for a in f.about}
    need = {*block.parts, *block.params, *(["unused"] if block.unused else [])}
    need |= {
        n for n, p in block.ports.items()
        if p.kind != "ground" and not _plain_pin(n, block) and (p.low, p.high) != (None, None)
    }  # fmt: skip
    if any(isinstance(a, float) for a in block.amps.values()):
        need.add("amps")
    known = {*need, *block.ports, *block.calcs, "amps", "unused"}
    faults = [f"nothing says why {n} is as it is" for n in sorted(need - told)]
    faults += [f"a fact or choice is about {n!r}, which is not in the block" for n in sorted(told - known)]
    return _line("reasons", faults, f"{len(block.facts)} facts, {len(block.choices)} own choices")


def _plain_pin(name: str, block: Block) -> bool:
    """A bare controller pin that has the range of the supply."""
    port = block.ports[name]
    supply = block.ports.get("V3V3")
    return bool(supply and port.kind == "signal" and port.high == supply.high)


async def check_quotes(block: Block, cache: Path) -> CheckLine:
    faults, missing, sheets = [], [], {}
    for key, source in block.sources.items():
        try:
            sheets[key] = await page_texts(await load_pdf(source.url, [], cache), cache)
        except DatasheetError as e:
            missing.append(f"{source.title}: {e}")
    for fact in block.facts:
        if fact.source not in sheets:
            continue
        page = sheets[fact.source].get(fact.page, "")
        numeric = any(c.isdigit() for c in fact.quote)
        if not (printed_on if numeric else quote_on_page)(fact.quote, page):
            faults.append(f"page {fact.page} of {fact.source} does not say {fact.quote!r}")
        if fact.limit:
            faults += _not_quoted(fact.limit, fact.quote)
    if missing and not faults:
        return CheckLine(check="quotes", result="not checked", detail="; ".join(missing)[:900])
    return _line("quotes", faults, f"{len(block.facts)} quotes found on their pages")


def _not_quoted(limit, quote: str) -> list[str]:
    said = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", quote)}
    return [
        f"{limit.part} {limit.parameter}: {x:g} is not in its quote"
        for x in (limit.low, limit.typical, limit.high) if x and abs(x) not in said
    ]  # fmt: skip


def check_values(block: Block) -> CheckLine:
    faults, seen = [], 0
    for case in block.cases:
        for part in expand(block, "B1", case.params, set()).parts:
            kind = part.ref.rstrip("0123456789")
            if kind not in ("R", "C", "L"):
                continue
            seen += 1
            value = plain(part.value)
            series = {"R": ("E24", "E96"), "C": ("E12",), "L": ("E12", "E24")}[kind]
            if not value or not is_standard(value, *series):
                faults.append(f"{part.ref}: {part.value} is not a standard value")
    for ref, part in block.parts.items():
        size = _SIZE.search(part.footprint)
        volts = next((r.most for r in part.ratings if r.kind == "volts"), None)
        if ref[0] == "C" and part.dielectric != "C0G":
            most = next((c for v, c in CERAMICS.get(size[1] if size else "", ()) if volts and volts <= v), 0)
            if not volts or (plain(part.value) or 1) > most * 1.001:
                faults.append(f"{ref}: {part.value} for {volts} V in this size is hard to buy")
        if not part.mpn:
            faults.append(f"{ref} has no part number")
    return _line("values", sorted(set(faults)), f"{seen} values are standard sizes")


def check_ratings(block: Block) -> CheckLine:
    faults, seen, least = [], 0, 1e9
    for case in block.cases:
        values = settle(block, case.params)
        for ref, part in block.parts.items():
            for rating in part.ratings:
                sees, seen = number(rating.sees, values), seen + 1
                factor = CERAMIC if ref[0] == "C" else MARGIN[rating.kind]
                least = min(least, rating.most / sees)
                if rating.most < sees * factor - 1e-9:
                    faults.append(
                        f"{ref} takes {rating.most:g} ({rating.kind}) and sees {sees:.3g} in case "
                        f"{case.name!r}; it needs {factor:g} times that"
                    )
        faults += [f"{ref} has no rating" for ref, p in block.parts.items() if ref[0] == "C" and not p.ratings]
    return _line("ratings", sorted(set(faults)), f"{seen} ratings, the smallest margin is {least:.2f} times")


async def check_circuit(block: Block, toolkit: Toolkit) -> CheckLine:
    faults = []
    for case in block.cases:
        plan = solo_plan(block, case, get_machine(FABS[0]), toolkit).plan
        found = await asyncio.to_thread(toolkit.circuit_check, netlist_design(plan), plan.facts)
        found = [*found, *heat_findings(plan)]
        faults += [
            f"{case.name}: {f.title}" for f in found
            if f.severity != Severity.info and not f.is_gap
        ]  # fmt: skip
    return _line("circuit", faults, "the circuit checks find nothing")


async def check_board(
    block: Block, fab: str, toolkit: Toolkit, *, jobs: int | None = None,
    keep: Path | None = None, on_board: Callable[[Design], None] = lambda _: None,
) -> CheckLine:  # fmt: skip
    """The block alone, placed and routed, must pass every check here and KiCad's DRC."""
    from ...engine.drc import export_and_check
    from ...engine.modules import Modules

    machine = get_machine(fab)
    faults, good = [], []
    for case in block.cases:
        saved = solo_plan(block, case, machine, toolkit)
        tried = await relayout(saved.model_dump(mode="json"), machine, candidates=TRIES, jobs=jobs)
        legal = [c for c in tried if c.legal]
        if not legal:
            faults.append(f"{case.name}: no layout of {len(tried)} is legal: {tried[0].lost_because}")
            continue
        judged = net_amps(saved.plan)
        blind = [n for n, a in saved.plan.currents.items() if judged.get(n, 0) < a]
        if blind:
            faults.append(f"{case.name}: nothing judged the copper of {', '.join(blind)}")
        refused = []
        for n, candidate in enumerate(legal, 1):
            with tempfile.TemporaryDirectory(prefix="block-") as tmp:
                folder = Path(tmp) / "board"
                found, _ = await asyncio.to_thread(
                    export_and_check, Modules(), candidate.design, folder / "board.kicad_pcb", machine
                )
                wrong = [f.title for f in found if f.severity == Severity.error]
                if keep and not wrong:
                    name = f"{block.id}-{fab}-{block.cases.index(case)}"
                    shutil.copytree(folder, keep / name)
            if not wrong:
                on_board(candidate.design)
                skipped = f" after KiCad refused {n - 1}" if n > 1 else ""
                good.append(f"{case.name}: {len(legal)} of {len(tried)} layouts legal, KiCad accepts one{skipped}")
                break
            refused += wrong[:1]
        else:
            faults.append(f"{case.name}: KiCad refuses all {len(legal)} layouts: {refused[0]}")
    return _line(f"board on {fab}", faults, "; ".join(good))


def refuse_kept(block: Block, keep: Path) -> None:
    """A board kept earlier may have been edited since, so it is never replaced."""
    for fab in FABS:
        for n in range(len(block.cases)):
            folder = keep / f"{block.id}-{fab}-{n}"
            if os.path.lexists(folder):
                raise BlockError(
                    f"{folder.absolute()} already exists. Move it away or keep the boards in "
                    "another folder"
                )


async def check_block(
    block: Block, *, toolkit: Toolkit | None = None, cache: Path | None = None,
    boards: bool = True, jobs: int | None = None, keep: Path | None = None,
    on_board: Callable[[Design], None] = lambda _: None,
) -> Record:  # fmt: skip
    if keep and boards:
        refuse_kept(block, keep)
    toolkit = toolkit or Toolkit()
    lines = [check_pins(block, toolkit)]
    if lines[0].result == "passed":
        lines += [check_cover(block), check_values(block), check_ratings(block)]
        lines.append(await check_quotes(block, cache or user_cache()))
        lines.append(await check_circuit(block, toolkit))
    if boards and all(x.result != "failed" for x in lines):
        done, passed_by = 0, []
        for fab in FABS:
            try:
                real_parts(expand(block, "B1", {}, set()), toolkit, get_machine(fab))
            except BlockError as e:
                passed_by.append(str(e))
                continue
            lines.append(await check_board(block, fab, toolkit, jobs=jobs, keep=keep, on_board=on_board))
            done += 1
            if done == 2:
                break
        if done < 2:
            lines.append(_line("boards", passed_by))
    elif not boards:
        lines.append(CheckLine(check="boards", result="not checked"))
    return Record(digest=digest(block), checked_on=date.today().isoformat(), lines=lines)


def save_record(block: Block, record: Record, board: Design | None = None) -> None:
    """Keep what a person wrote only while the block is still the one they saw."""
    path = RECORDS / f"{block.id}.json"
    if path.is_file():
        old = Record.model_validate_json(path.read_text(encoding="utf-8"))
        if old.digest == record.digest:
            record = record.model_copy(update={"person": old.person, "measured": old.measured})
    path.parent.mkdir(exist_ok=True)
    path.write_text(record.model_dump_json(indent=1) + "\n", encoding="utf-8")
    if board:
        # Without a time stamp the same board gives the same file.
        board = board.model_copy(update={"source": f"{block.id} alone"})
        path.with_suffix(".board.json.gz").write_bytes(
            gzip.compress(board.model_dump_json().encode(), mtime=0)
        )
