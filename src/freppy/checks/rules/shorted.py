from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from ...models import Part
from .. import names, values
from ..circuit import Circuit, at
from ..kinds import has_prefix
from ..registry import Hit, rule

_LINK = re.compile(
    r"net-?_?tie|jumper|solder|\blink\b|shunt|bridge|test_?point|mounting", re.IGNORECASE
)


def _led_without_limit(c: Circuit, net: str) -> str | None:
    """An LED on this net with no resistor of its own, which the bypassed one was meant for."""
    for part, _ in c.on(net):
        if not re.search(r"(?:\b|_)LED(?:\b|_)", f"{part.lib_id} {part.value} {part.footprint}"):
            continue
        nets = [n for pin in part.pins if (n := c.net(part, pin))]
        if len(part.pins) == 2 and not any(c.neighbours(n, "R") for n in nets if not c.is_rail(n)):
            return part.ref
    return None


# What the part no longer does once both sides are one net.
_LOST = {
    "D": "a diode that no longer blocks reverse or back-fed current",
    "F": "a fuse that no longer interrupts a fault",
    "SW": "a switch that can never open the circuit",
    "BT": "a battery shorted by its own net",
}


@dataclass(frozen=True)
class _Bypassed:
    part: Part
    note: str
    confidence: float
    sure: bool


def _bypassed(c: Circuit, part: Part, net: str) -> _Bypassed | None:
    text = f"{part.lib_id} {part.value} {part.footprint}"
    if has_prefix(part.ref, "NT") or _LINK.search(text):
        return None
    kind = c.kind(part)
    if kind == "SW":
        if names.is_ground(net) and len(part.pins) > 2:
            return None  # Usually only the shell tabs are wired.
        return _Bypassed(part, "", 0.95 if c.is_positive(net) else 0.7, c.is_positive(net))
    if kind != "R":
        return _Bypassed(part, "", 0.95, True)
    ohms = values.resistance(part.value)
    if ohms == 0:
        return None
    if led := _led_without_limit(c, net):
        note = f"{led} on the same net has no current-limiting resistor."
        return _Bypassed(part, note, 0.9 if ohms is None else 0.95, True)
    if ohms is None:
        # It may be a 0R link used to cross a track.
        return _Bypassed(part, f"If {part.ref} is a 0R link, set its value to 0R.", 0.6, False)
    return _Bypassed(part, "", 0.95, True)


@rule("shorted-part", "Both sides of a part are on one net", "error")
def shorted_part(c: Circuit):
    # Connectors and unknown parts may double a pin on purpose.
    by_net: dict[str, list[_Bypassed]] = defaultdict(list)
    for part in c.of_kind("R", "C", "L", "FB", "D", "X", "F", "SW", "BT"):
        if (net := c.shorted_net(part)) and (found := _bypassed(c, part, net)):
            by_net[net].append(found)
    for net, group in sorted(by_net.items()):
        group.sort(key=lambda b: b.part.ref)
        refs = [b.part.ref for b in group]
        listed = " and ".join(filter(None, [", ".join(refs[:-1]), refs[-1]]))
        short = names.leaf(net)
        lines = [
            f"{b.part.ref} ({b.part.value or 'no value'}) has every connected pin on {net}: "
            f"{_LOST.get(c.kind(b.part), 'it does nothing in the circuit')}."
            for b in group
        ]
        series = [b.part.ref for b in group if c.kind(b.part) != "C"]
        if series and not names.is_auto(net):
            what = "power label" if c.is_rail(net) else "label"
            lines.append(
                f"Likely cause: the same {what} {short} was placed on both sides of "
                f"{' and '.join(series)}, which merges two nets that should be separate."
            )
        sure = [b for b in group if b.sure]
        yield Hit(
            title=f"{listed} {'have' if len(refs) > 1 else 'has'} both sides on {short}",
            detail=" ".join([*lines, *(b.note for b in group if b.note)]),
            locations=[at(b.part, p, net) for b in group for p in b.part.pins if c.net(b.part, p)],
            evidence=[c.cite_part(b.part) for b in group],
            confidence=max(b.confidence for b in sure or group),
            # A resistor of unknown value may be a link; a switch is not.
            severity="error"
            if sure
            else "warning"
            if any(c.kind(b.part) == "SW" for b in group)
            else "info",
        )
