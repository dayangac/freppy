from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ...author.circuit import _search, _take
from ...author.schemas import PartNeed, Pick
from ...author.sizes import mismatch
from ...models import Cite, Machine, PartFacts
from .model import Figure

# Parts that any maker sells in the same shape, so an unknown name stops nothing.
_PLAIN = {"R", "C", "L", "FB", "H", "TP", "MH", "Y", "BT", "D"}
# 16MHz or 100uF is a value, not the name of a part.
_VALUE = re.compile(r"\d+(?:[.,]\d+)?(?:[pnuµmkMG]|)(?:Hz|F|H|V|A|W|R|Ohm|mm|)", re.IGNORECASE)
_SUPPLY = re.compile(r"\bsupply\b|\bv(?:cc|dd|in|m|bus|\+)", re.IGNORECASE)
MAX_FACT_FILES = 500


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _part_numbers(value: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9-]{5,}", value)
    return [w for w in words if re.search(r"[A-Za-z]", w) and re.search(r"\d", w)
            and not _VALUE.fullmatch(w)]  # fmt: skip


def look_up(toolkit: Any, machine: Machine, need: PartNeed) -> tuple[str, dict[str, str]]:
    """Why a part may stop the build, and the nearest part that would not. Costs nothing.

    Both are empty for a part that the library has.
    """
    symbols, footprints = _search(toolkit, need)
    fit = None
    for s in range(len(symbols)):
        for f in range(len(footprints)):
            pick = Pick(ref=need.ref, symbol=s, footprint=f, reason="", symbol_queries=[],
                        footprint_queries=[])  # fmt: skip
            part, _, _ = _take(toolkit, machine, need, pick, symbols, footprints)
            if part and not mismatch(part, need.dimensions):
                fit = symbols[s].name, footprints[f][0]
                break
        if fit:
            break
    if fit is None:
        return f"The library has no part that fits {need.value}.", {}
    names = _key(" ".join([*(h.name for h in symbols), *(f for f, _ in footprints)]))
    exact = _part_numbers(need.value)
    if need.ref.rstrip("0123456789") in _PLAIN or need.value.startswith("Conn"):
        return "", {}
    if not exact or any(_key(n)[:6] in names for n in exact):
        return "", {}
    near = {"value": fit[1].split(":")[-1], "symbol": fit[0], "footprint": fit[1].split(":")[-1]}
    return f"{need.value} is not in the library.", near


def known_facts(cache: Path) -> dict[str, PartFacts]:
    """Datasheet facts that earlier builds and checks have already paid for."""
    found = {}
    folder = cache / "facts"
    for path in sorted(folder.glob("*.json"))[:MAX_FACT_FILES] if folder.is_dir() else ():
        try:
            facts = PartFacts.model_validate(json.loads(path.read_bytes())["facts"])
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            continue
        found[_key(facts.mpn)] = facts
    return found


def supply_range(value: str, facts: dict[str, PartFacts]) -> tuple[Figure, str] | None:
    """The supply voltage that the datasheet allows a chip, with its page."""
    names = [_key(n) for n in _part_numbers(value)]
    match = next((f for k, f in facts.items() if any(n.startswith(k) for n in names)), None)
    if match is None:
        return None
    for limit in match.limits:
        good = limit.kind == "recommended" and limit.unit == "V" and limit.max is not None
        if good and limit.cite and _SUPPLY.search(limit.parameter):
            low = "" if limit.min is None else f"{limit.min:g} to "
            return (
                Figure(value=limit.max, basis="datasheet", cite=_cited(match.mpn, limit.cite)),
                f"{low}{limit.max:g} V",
            )
    return None


def _cited(mpn: str, cite: Cite) -> str:
    page = f", page {cite.page}" if cite.page else ""
    return f"{mpn} datasheet{page}"
