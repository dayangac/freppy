from __future__ import annotations

from .model import KNOWN, Expect, Place, Step


def number(value: float, unit: str) -> str:
    if unit == "Ω":
        for scale, name in ((1e6, "MΩ"), (1e3, "kΩ")):
            if value >= scale:
                return f"{value / scale:.3g} {name}"
    return f"{value:.4g} {unit}"


def expected(e: Expect) -> str:
    """The value to expect in words, or that it is not known."""
    if e.unit == "Ω":
        return (
            "not known; near 0 Ω is a short"
            if e.high is None
            else f"at most {number(e.high, e.unit)}"
        )
    said = "not known" if e.value is None else number(e.value, e.unit)
    if e.low is not None and e.high is not None:
        return f"{said} ({e.low:.4g} to {number(e.high, e.unit)})"
    if e.high is not None:
        return f"{said} (at most {number(e.high, e.unit)})"
    if e.low is not None:
        return f"{said} (at least {number(e.low, e.unit)})"
    return said if e.value is None else f"{said} (range not known)"


def spot(p: Place) -> str:
    head = f"{p.ref} pin {p.pin}" if p.pin else p.ref
    name = p.name.replace("~{", "").replace("}", "")
    inside = ", ".join(
        x
        for x in (
            name,
            p.net if p.net and p.net not in p.note else "",
            f"{p.side} side" if p.side and p.side != "both" else "",
        )
        if x
    )
    return f"{head}{f' ({inside})' if inside else ''}{f': {p.note}' if p.note else ''}"


def basis(step: Step) -> str:
    """How the step is known, with the pages."""
    pages = sorted({c.page for c in step.cites if c.page})
    said = f", page{'s' if len(pages) > 1 else ''} {', '.join(map(str, pages))}" if pages else ""
    return KNOWN[step.known] + said
