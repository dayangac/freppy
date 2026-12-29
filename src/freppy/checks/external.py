from __future__ import annotations

import hashlib
from collections.abc import Iterator
from typing import Any

from ..models import Cite, Finding, Location, Severity

SOURCE = "kicad-happy"

# Older reports use the upper-case names.
_SEVERITY = {
    "critical": Severity.error,
    "high": Severity.error,
    "error": Severity.error,
    "medium": Severity.warning,
    "warn": Severity.warning,
    "warning": Severity.warning,
}
# "deterministic" describes how the rule ran, not how often it is right.
_CONFIDENCE = {"datasheet-backed": 0.85, "deterministic": 0.75}
# Paperwork gaps such as a missing MPN are not electrical faults, whatever their severity.
_PAPERWORK = {"sourcing", "lifecycle", "verification", "completeness"}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _pins(item: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """Pins come as {"ref", "pin"}, {"component", "pin_number"} or "R1.2"."""
    for pin in _list(item.get("pins")):
        if isinstance(pin, dict):
            ref = pin.get("ref") or pin.get("component")
            number = pin.get("pin") or pin.get("pin_number")
        elif isinstance(pin, str):
            ref, _, number = pin.partition(".")
        else:
            continue
        if ref and number and not str(ref).startswith("#"):
            yield str(ref), str(number)


def _locations(item: dict[str, Any]) -> list[Location]:
    pins = list(dict.fromkeys(_pins(item)))
    with_pin = {ref for ref, _ in pins}
    parts = [r for r in map(_text, _list(item.get("components"))) if r and not r.startswith("#")]
    # Its generated names for unlabelled nets do not exist in the design.
    nets = [n for n in map(_text, _list(item.get("nets"))) if n and not n.startswith("__unnamed")]
    return [
        *(Location(ref=ref, pin=pin) for ref, pin in pins),
        *(Location(ref=ref) for ref in dict.fromkeys(parts) if ref not in with_pin),
        *(Location(net=net) for net in dict.fromkeys(nets)),
    ]


def _convert(item: dict[str, Any]) -> Finding | None:
    title = _text(item.get("summary")) or _text(item.get("title"))
    rule = _text(item.get("rule_id")) or _text(item.get("detector"))
    if not title or not rule or item.get("suppressed") is True:
        return None
    severity = _SEVERITY.get(_text(item.get("severity")).lower(), Severity.info)
    advice = _text(item.get("recommendation"))
    locations = _locations(item)
    # Its info entries are mostly an inventory of recognised circuits or notes on skipped steps.
    if severity is Severity.info and not (advice and locations):
        return None
    if _text(item.get("category")).lower() in _PAPERWORK:
        severity = Severity.info
    description = _text(item.get("description")) or title
    key = _text(item.get("finding_id")) or "\n".join(
        [rule, title, *(f"{x.ref}|{x.pin}|{x.net}" for x in locations)]
    )
    return Finding(
        id=f"{SOURCE}-{hashlib.sha256(key.encode()).hexdigest()[:10]}",
        rule=f"{SOURCE}/{rule}",
        severity=severity,
        title=title,
        detail=f"{description} Suggested: {advice}" if advice else description,
        locations=locations,
        evidence=[Cite(source=SOURCE, quote=f"{rule}: {description}"[:400])],
        origin="external",
        confidence=_CONFIDENCE.get(_text(item.get("confidence")).lower(), 0.5),
    )


def from_kicad_happy(report: dict[str, Any]) -> list[Finding]:
    """Convert one kicad-happy analyzer report. Its suggested fixes stay text, never edits."""
    found: dict[str, Finding] = {}
    for item in _list(report.get("findings")) if isinstance(report, dict) else []:
        if isinstance(item, dict) and (finding := _convert(item)):
            found.setdefault(finding.id, finding)
    return list(found.values())
