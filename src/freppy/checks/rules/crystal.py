from __future__ import annotations

import re

from ...models import Part, Pin
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule

_CRYSTAL = re.compile(r"crystal|xtal|quartz|\d\s*[mk]hz\b", re.IGNORECASE)
_FOUR = re.compile(r"(?<!\d)4[-_ ]?(?:pin|pad)s?(?![a-z])", re.IGNORECASE)
_ORDER = re.compile(r"GND([1-4])([1-4])(?!\d)")
_ACTIVE = {"VDD", "VCC", "OUT", "OUTPUT", "EN", "OE", "ST", "E/D", "TRI-STATE"}
_OSCILLATOR = re.compile(
    r"((?:[A-Z]+_)?(?:XTAL|XOSC|TOSC|OSC|XC|XT|X)_?(?:32K?_?)?)(IN|OUT|I|O|1|2|P|N)(_?(?:32K?)?)"
)
_OTHER = {"IN": "OUT", "I": "O", "1": "2", "P": "N"}
_OTHER |= {b: a for a, b in _OTHER.items()}
SERIES = 3000


def _is_crystal(c: Circuit, part: Part) -> bool:
    """A bare crystal, not an oscillator module, a resonator or a connector called X1."""
    text = f"{part.lib_id or ''} {part.footprint or ''} {part.value} {part.mpn or ''}"
    if not _CRYSTAL.search(text) or re.search(
        r"oscillator|resonator|tcxo|vcxo", text, re.IGNORECASE
    ):
        return False
    return not any(
        c.pin_tokens(part, p) & _ACTIVE
        or (c.is_rail(n := c.net(part, p)) and not names.is_ground(n))
        for p in part.pins
    )


def _has_four_pads(c: Circuit, part: Part) -> bool:
    pads = {p.number for p in c.pads.get(part.ref, []) if p.number}
    if pads:
        return pads == {"1", "2", "3", "4"}
    return {p.number for p in part.pins} == {"1", "2", "3", "4"} or bool(
        _FOUR.search(part.footprint or "")
    )


def _stated_order(c: Circuit, part: Part) -> set[str] | None:
    """The two crystal pads, where the datasheet, the pin names or the part's name state them."""
    known = c.facts.get(part.ref)
    if known and {p.number for p in known.pins} >= {"1", "2", "3", "4"}:
        lid = {
            p.number for p in known.pins
            if names.is_ground_pin(p.name) or re.search(r"\b(?:gnd|ground|case|lid|cover)\b", f"{p.name} {p.function}", re.IGNORECASE)
        }  # fmt: skip
        if len(lid) == 2:
            return {"1", "2", "3", "4"} - lid
    named = {
        p.number for p in part.pins if c.pin_tokens(part, p) & {"G"} or names.is_ground_pin(p.name)
    }
    if len(named) == 2:
        return {"1", "2", "3", "4"} - named
    if match := _ORDER.search(f"{part.lib_id or ''} {part.footprint or ''}"):
        return {"1", "2", "3", "4"} - set(match.groups())
    return None


def _signals(c: Circuit, part: Part) -> list[tuple[Pin, str]]:
    return [
        (p, n) for p in part.pins
        if (n := c.net(part, p)) and not names.is_ground(n) and any(q.ref != part.ref for q, _ in c.on(n))
    ]  # fmt: skip


@rule("crystal-pads", "Crystal is wired to its metal lid", "warning")
def crystal_pads(c: Circuit):
    for part in c.of_kind("X"):
        if not _is_crystal(c, part) or not _has_four_pads(c, part):
            continue
        wired = _signals(c, part)
        used = {p.number for p, _ in wired}
        if len(wired) != 2 or len(used) != 2 or len({n for _, n in wired}) != 2:
            continue
        stated = _stated_order(c, part)
        if used == stated or (stated is None and used in ({"1", "3"}, {"2", "4"})):
            continue
        a, b = sorted(used)
        right = " and ".join(sorted(stated)) if stated else "1 and 3"
        reason = (
            f"Its pin order puts the crystal on pads {right}." if stated
            else "On most four-pad crystals the crystal is on pads 1 and 3, and pads 2 and 4 are the "
            "metal lid, which is grounded. Check the pin order in the datasheet."
        )  # fmt: skip
        yield Hit(
            title=f"{part.ref} has its signals on pads {a} and {b}; the crystal is "
            f"{'' if stated else 'usually '}on {right}",
            detail=f"{reason} With a signal on the lid the oscillator does not start.",
            locations=[at(part, p, n) for p, n in wired],
            evidence=[c.cite_part(part)],
            confidence=0.85 if stated else 0.7,
        )


def _halves(c: Circuit, part: Part, pin: Pin) -> set[tuple[str, str, str]]:
    known = c.pin_tokens(part, pin) | set(c.functions(part).pins.get(pin.number, []))
    found = (_OSCILLATOR.fullmatch(t) for t in known)
    return {(m[1], m[2], m[3]) for m in found if m}


@rule(
    "crystal-pin-grounded",
    "Oscillator pin is grounded although a crystal is fitted",
    "error",
)
def crystal_pin_grounded(c: Circuit):
    seen = set()
    for part in c.of_kind("X"):
        if not _is_crystal(c, part):
            continue
        near = {
            n for _, net in _signals(c, part) for n in c.joined(net, SERIES) if not c.is_rail(n)
        }
        ends = [(chip, pin, net) for net in sorted(near) for chip, pin in c.chips(net)]
        for chip, pin, net in ends:
            wanted = {(a, _OTHER[side], z) for a, side, z in _halves(c, chip, pin)}
            # A pin can serve two oscillators; the crystal needs only one complete pair.
            if any(q.ref == chip.ref and wanted & _halves(c, q, p) for q, p, _ in ends):
                continue
            for other in chip.pins:
                ground = c.net(chip, other)
                if not names.is_ground(ground) or not wanted & _halves(c, chip, other):
                    continue
                if (chip.ref, other.number) in seen:
                    continue
                seen.add((chip.ref, other.number))
                yield Hit(
                    title=f"{chip.ref} pin {other.number} ({other.name}) is on {ground}, but crystal "
                    f"{part.ref} needs it",
                    detail=f"{part.ref} is on {chip.ref} pin {pin.number} ({pin.name}). The other "
                    "pin of the same oscillator is grounded, so it cannot start.",
                    locations=[at(chip, other, ground), at(part)],
                    evidence=[c.cite_part(chip), c.cite_net(net)],
                    confidence=0.9,
                )
