from __future__ import annotations

import re
from collections.abc import Sequence

from ..models import Machine
from .ampacity import widths_for
from .plan import Plan
from .schemas import PartNeed

_WIDTH = re.compile(r"\b(?:tracks?|traces?)\b", re.IGNORECASE)
_MM = re.compile(r"\d(?:[.,]\d+)?\s*mm\b", re.IGNORECASE)
_WIDE = re.compile(r"\bwid(?:e|th|er)\b", re.IGNORECASE)


def _plain(text: str) -> str:
    text = text.lower().replace("µ", "u").replace("μ", "u").replace("ω", "ohm")
    return re.sub(r"(?<=\d)\s+(?=[a-z])", "", text)


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _numbers(text: str) -> list[str]:
    """Part numbers in a text: five characters or more, with letters and digits."""
    words = re.findall(r"[A-Za-z0-9-]{5,}", text)
    return [_key(w) for w in words if re.search(r"[A-Za-z]{2}", w) and re.search(r"\d", w)]


def _same(a: str, b: str) -> bool:
    return a.startswith(b) or b.startswith(a)


def _tells(text: str, value: str) -> bool:
    """Whether the text states this value or part number."""
    plain = _plain(value).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", plain):
        return bool(re.search(rf"(?<![\d.]){re.escape(plain)}(?:ohm|r\b)", _plain(text)))
    if re.fullmatch(r"\d+(?:\.\d+)?[a-z]{1,3}", plain):
        return bool(re.search(rf"(?<![\d.]){re.escape(plain)}(?:ohms?)?(?![a-z0-9])", _plain(text)))
    return any(_same(a, b) for a in _numbers(value) for b in _numbers(text))


def _sizes(text: str) -> set[str]:
    return set(re.findall(r"(?<!\d)\d{4}(?!\d)", text))


def _listed(refs: Sequence[str]) -> str:
    shown = [*refs[:4], *([f"{len(refs) - 4} more"] if len(refs) > 4 else [])]
    return f"{', '.join(shown[:-1])} and {shown[-1]}" if len(shown) > 1 else shown[0]


def corrections(
    assumptions: list[str], needs: list[PartNeed], plan: Plan, machine: Machine
) -> dict[int, str]:
    """What the finished circuit has in place of what an early assumption said, by its index."""
    found = {}
    for n, text in enumerate(assumptions):
        changes: dict[str, list[str]] = {}
        for need in needs:
            part = plan.part(need.ref)
            if part is None:
                continue
            if _tells(text, need.value) and not _tells(text, part.value):
                changes.setdefault(f"now {part.value}, not {need.value}", []).append(need.ref)
                continue
            asked = _sizes(" ".join(need.footprint_queries)) & _sizes(text)
            if asked and not _sizes(part.source) & _sizes(text):
                name = part.source.rpartition(":")[2]
                changes.setdefault(f"now in footprint {name}", []).append(need.ref)
        said = [f"{_listed(r)} {'are' if len(r) > 1 else 'is'} {what}" for what, r in changes.items()]
        if _WIDTH.search(text) and _WIDE.search(text) and _MM.search(text):
            wide = sorted(widths_for(plan, machine).items(), key=lambda w: (-w[1], w[0]))[:6]
            made = ", ".join(f"{net} {w:.2f} mm" for net, w in wide)
            said.append(
                f"the build sets track widths from the stated currents: {made}" if made
                else "the build sets track widths, and no current is stated"
            )  # fmt: skip
        if said:
            found[n] = "; ".join(said)
    return found
