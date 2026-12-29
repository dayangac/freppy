"""`python -m bench.cleanreview` checks the datasheet review of the clean designs.

Each entry in corpus/clean_review.json (dev) and heldout_review.json names pins, their nets and a
quote from a cited page. A pinout that exists only as a drawing has `figure` instead: what a person
read there, not checked by code. `not_active` marks a crystal, header or the like whose reference only
looks like an active part.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from freppy.ingest import load
from freppy.models import Design

from .cases import CACHE, CORPUS, PRIVATE, Case, load_cases
from .corpus import build

REVIEWS = (CORPUS / "clean_review.json", CORPUS / "heldout_review.json")
_ACTIVE = re.compile(r"(?:U|IC|Q|VR|K)\d")


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: str
    ref: str
    pins: dict[str, str | None] = {}
    sheet: str = ""
    page: int = 0
    quote: str = ""
    figure: str = ""
    verdict: Literal["right", "wrong", "not_active"]
    note: str = ""


@cache
def pages(sha256: str) -> dict[int, str]:
    pdf = CACHE / "datasheets" / f"{sha256}.pdf"
    if not pdf.exists():
        pdf = PRIVATE / "datasheets" / pdf.name
    done = subprocess.run(
        [sys.executable, "-m", "freppy.review.pdftext", str(pdf)],
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    )
    return dict(json.loads(line) for line in done.stdout.splitlines())


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def problems(entry: Entry, case: Case, design: Design, text: dict[int, str]) -> list[str]:
    out = []
    part = design.part(entry.ref)
    for number, net in entry.pins.items():
        pin = part.pin(number) if part else None
        if pin is None or pin.net != net:
            out.append(f"{case.id} {entry.ref}.{number} is not on {net}")
    if entry.figure and not entry.quote:
        return out
    if len(_squash(entry.quote)) < 8 or _squash(entry.quote) not in _squash(
        text.get(entry.page, "")
    ):
        out.append(f"{case.id} {entry.ref}: quote is not on page {entry.page} of {entry.sheet}")
    return out


def uncovered(design: Design, entries: list[Entry]) -> list[str]:
    seen = {e.ref for e in entries}
    return [p.ref for p in design.parts if _ACTIVE.match(p.ref) and not p.dnp and p.ref not in seen]


def main() -> int:
    entries = [Entry.model_validate(e) for p in REVIEWS for e in json.loads(p.read_text())]
    failed = 0
    for case in (c for c in load_cases() if c.kind == "clean"):
        mine = [e for e in entries if e.case == case.id]
        design = load(Path(build(case)) / "design.kicad_sch")
        sheets = {s.name: s.sha256 for s in case.datasheets}
        found = [
            p
            for e in mine
            if e.verdict != "not_active"
            for p in (
                problems(e, case, design, pages(sheets[e.sheet]))
                if e.sheet in sheets
                else [f"{case.id} {e.ref}: {e.sheet} is not a pinned datasheet"]
            )
        ]
        left = uncovered(design, mine)
        failed += bool(found)
        wrong = sum(e.verdict == "wrong" for e in mine)
        print(f"{case.id}: {len(mine)} entries, {wrong} wrong, parts left: {', '.join(left) or 0}")
        print("".join(f"  {p}\n" for p in found), end="")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
