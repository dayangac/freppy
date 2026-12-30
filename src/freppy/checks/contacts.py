from __future__ import annotations

import re

from ..models import Part, Pin
from .circuit import Circuit
from .names import is_ground

_RELAY = re.compile(r"(?:^|[^A-Za-z])relays?(?:$|[^A-Za-z])", re.IGNORECASE)
_NO_RELAY = re.compile(r"Driver_Relay|relay[ _-]?(?:driver|output|out\b|in\b|header|socket)|ULN2\d{3}", re.IGNORECASE)
_OPTO = re.compile(
    r"Relay_SolidState|\bMOC30\d\d|\bMOC31\d\d|\bFOD4[012]\d|\bTLP(?:16\d|26\d|30[2-6]\d|35\d\d?)|\bIL42\d\d?|opto-?triac",
    re.IGNORECASE,
)
_MAINS_RATED = re.compile(r"\b(?:125|230|240|250)\s?V(?:\s?AC)?\b", re.IGNORECASE)
_TRIAC_ENDS = ({"A1", "A2"}, {"MT1", "MT2"}, {"T1", "T2"})
# Contacts by IEC 60947-5-1 end in 1 to 8; A1, A2, B1 and B2 are coils.
_IEC = re.compile(r"[1-9][1-8][AB]?")
_COIL = re.compile(r"[AB][123]|COIL.*|[+-]|K[+-]", re.IGNORECASE)
_NOT_CONTACT = {"NC", "SH", "PE", "MP", "EARTH", "GND", "K", "L"}


def _said(part: Part) -> str:
    return " ".join(filter(None, (part.lib_id, part.value, part.mpn, part.footprint)))


def _coil_by_wiring(c: Circuit, part: Part) -> set[str]:
    """The two nets of a coil whose pins only have numbers: a diode lies across them, or a driver pulls one."""
    nets = {n for pin in part.pins if (n := c.net(part, pin))}
    across = {
        frozenset((net, far)) for net in nets for _, far in c.neighbours(net, "D") if far in nets - {net}
    }
    if not across:
        driven = {n for n in nets if not c.is_rail(n) and any(c.kind(p) in ("Q", "U") for p, _ in c.on(n))}
        rails = {n for n in nets if c.is_rail(n)}
        across = {frozenset((a, b)) for a in driven for b in rails}
    return set(next(iter(across))) if len(across) == 1 else set()


def _relay(c: Circuit, part: Part, pins: list[Pin]) -> list[Pin]:
    coil = [p for p in pins if _COIL.fullmatch(p.number) or _COIL.fullmatch(p.name.strip("~") or "?")]
    if coil:
        return [p for p in pins if p not in coil]
    wired = _coil_by_wiring(c, part)
    return [p for p in pins if c.net(part, p) not in wired] if wired else []


def _solid_state(part: Part, pins: list[Pin]) -> list[Pin]:
    if any(_COIL.fullmatch(p.number) for p in pins):
        return [p for p in pins if _IEC.fullmatch(p.number)]
    numbers = [int(p.number) for p in part.pins if p.number.isdigit()]
    # The output is on the far side of the package, which may lack a pin.
    half = (max(numbers, default=0) + 1) // 2
    return [p for p in pins if p.number.isdigit() and int(p.number) > half]


def contact_pins(c: Circuit) -> dict[str, list[Pin]]:
    """Pins that switch something else: relay contacts, mains switches, triacs and their drivers."""
    found: dict[str, list[Pin]] = {}
    for part in c.parts:
        said, kind = _said(part), c.kind(part)
        pins = [
            p for p in part.pins
            if c.net(part, p) and p.name.upper() not in _NOT_CONTACT and p.number.upper() not in _NOT_CONTACT
        ]  # fmt: skip
        by_name = {p.name.upper() for p in pins}
        ends = next((e for e in _TRIAC_ENDS if e <= by_name and by_name & {"G", "GATE"}), None)
        if ends:
            pins = [p for p in pins if p.name.upper() in ends | {"A4", "TAB"}]
        elif _OPTO.search(said):
            pins = _solid_state(part, pins)
        elif kind in ("J", "TP", "H"):
            continue
        elif _RELAY.search(said.replace("_", " ")) and not _NO_RELAY.search(said):
            pins = _relay(c, part, pins)
        elif kind != "SW" or not _MAINS_RATED.search(said):
            continue
        if pins:
            found[part.ref] = pins
    return found


def switches_a_supply(c: Circuit, ref: str) -> bool:
    """A contact of this part is on a supply of the board, so the load gets that voltage."""
    part = next(p for p in c.parts if p.ref == ref)
    nets = {c.net(part, p) for p in contact_pins(c).get(ref, ())}
    return any(c.is_rail(n) and not is_ground(n) for n in nets)


def contact_nets(c: Circuit) -> dict[str, set[str]]:
    """The nets of the contacts of each part, without the board's own supplies and grounds."""
    found = {}
    for ref, pins in contact_pins(c).items():
        part = next(p for p in c.parts if p.ref == ref)
        nets = {n for p in pins if (n := c.net(part, p)) and not c.is_rail(n)}
        if nets:
            found[ref] = nets
    return found
