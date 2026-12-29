from __future__ import annotations

import re

from ..models import PinFact

MAX_PAGES = 8

# What a datasheet asks of the board: how a page mentions it, and how a requirement covers it.
_TOPICS = {
    "supply decoupling or input capacitors": (
        r"decoupl|bypass\s+cap|input\s+capacitor|(?:application|peripheral)\s+(?:circuit|schematic)[\s\S]*\d\s*[uµμn]F\b",
        r"decoupl|bypass|(?:input|supply)\s+cap",
    ),
    "output capacitor": (
        r"output\s+capacitor\s+(?:is|must|should|of|selection)|for\s+the\s+output\s+capacitor",
        r"output\s+cap",
    ),
    "inductor": (r"inductor\s+selection|recommended\s+inductor", r"inductor"),
    "crystal load capacitors": (r"(?:crystal|external)\s+load\s+cap|load\s+capacitors", r"load\s+cap"),
    "feedback divider": (r"(?:resisti\w+|voltage|feedback)\s+divider", r"divider"),
    "antenna keepout zone": (r"keep-?\s*out", r"keep-?\s*out"),
    "exposed pad connection": (
        r"\bEPAD\b|(?:exposed|thermal)\s+pad\s+(?:must|should|to\b)|solder\w*\s+the\s+(?:exposed|thermal)",
        r"\bE?PAD\b|exposed|thermal",
    ),
    "reset or enable circuit": (
        r"RC\s+delay|reset\s+circuit|external\s+reset\s+(?:circuit|capacitor)",
        r"\bRC\b|reset",
    ),
    "strapping or boot levels": (r"strapping\s+pin|boot\s+mode", r"strap|boot"),
    "pull-up or pull-down resistors": (
        r"(?:external|requires?\s+an?)\s+pull-?\s*(?:up|down)|pull-?up\s+resistor",
        r"pull-?\s*(?:up|down)",
    ),
    "pins that must not float": (
        r"(?:not|never)\s+(?:be\s+)?(?:left\s+|leave\s+)?(?:[\w/]+\s+){0,4}float",
        r"float|open\b|unconnected",
    ),
    "power-up sequence": (r"sequenc\w*\s+(?:must|should|is\s+required|requirement)", r"sequenc|power-?up"),
}  # fmt: skip
_FLAGS = re.IGNORECASE
_LISTS = re.compile(r"revision\s+history|table\s+of\s+contents|(?:\.\s?){12}", _FLAGS)
_GROUND = re.compile(r"[ADPS]?GND[ADPS]?|V?SS[AD]?", _FLAGS)
_PAD = re.compile(r"\bEPAD\b|\b(?:exposed|thermal)\s+(?:thermal\s+)?pad\b", _FLAGS)


def missed(pages: dict[int, str], sent: list[int], found: list[PinFact]) -> dict[str, list[int]]:
    """Topics that a sent page mentions and no requirement covers, with those pages."""
    said = "\n".join(f"{f.name}: {f.requirement}" for f in found)
    out = {}
    for topic, (mention, covered) in _TOPICS.items():
        if re.search(covered, said, _FLAGS):
            continue
        where = [
            n for n in sent if re.search(mention, pages[n], _FLAGS) and not _LISTS.search(pages[n])
        ]
        if where:
            out[topic] = where
    return out


def _names(pin: PinFact) -> set[str]:
    """How text may refer to a pin. One letter is too short to tell a name from a word."""
    parts = {pin.name, *re.split(r"[\s/()]+|-(?=\w)", pin.name)}
    parts |= {f"GP{p}" for p in parts if re.fullmatch(r"IO\d+", p)}
    return {p for p in parts if len(p) > 1 and re.search(r"[A-Za-z]", p)}


def _is_pad(pin: PinFact) -> bool:
    name = pin.name.strip()
    return pin.number == "EP" or bool(_PAD.search(name) or re.fullmatch(r"E?P|E?PAD", name, _FLAGS))


def _is_ground(pin: PinFact) -> bool:
    return _is_pad(pin) or bool(_GROUND.fullmatch(pin.name.strip()))


_UNUSED = re.compile(r"N\.?C\.?|DNC|NU|RSVD|RESERVED|NO CONNECT(?:ION)?", re.IGNORECASE)


def pins_named(topic: str, demand: str, pins: list[PinFact], given: list[str]) -> list[str]:
    """The pins a demand is about. A pin named in the topic settles it. One named only in the
    demand may be mentioned in passing, so the reply must have given the same pin."""
    read = {p.number for p in pins}
    if any(n and n not in read for n in given):
        # The table has no name for that pin, so another pin's name would mislead.
        return []
    for text in (topic, demand):
        found = [
            p
            for p in pins
            if any(re.search(rf"(?<![\w+]){re.escape(n)}(?![\w+])", text) for n in _names(p))
        ]
        pad = bool(_PAD.search(text))
        found += [p for p in pins if pad and _is_pad(p) and p not in found]
        # "Connect PG to GND" is about PG.
        found = [p for p in found if not _is_ground(p)] or found
        if not found:
            if pad:
                return []
            continue
        numbers = [p.number for p in found]
        if all(_UNUSED.fullmatch(p.name.strip()) for p in found):
            # Unused pins share a name but no role: some must float, others go to ground.
            return [n for n in given if n in numbers]
        one = len({p.name for p in found}) == 1
        agreed = set(given) <= set(numbers) if one else set(given) == set(numbers)
        return numbers if agreed or (one and text is topic) else []
    return []
