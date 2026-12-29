from __future__ import annotations

import re

from ...models import Fix, Part, Pin
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule
from .buses import identity

_LINE = re.compile(r"(CMD)|(?:DATA?|SD|D)([0-3])")
# Application processors pull these lines up from the boot code on.
_CONTROLLER = re.compile(r"\bMCU_|STM32|GD32F|ESP32", re.IGNORECASE)


def _card_lines(c: Circuit, part: Part) -> dict[str, tuple[Pin, str]]:
    """Command and data pins of a card socket wired for the four-bit bus."""
    if len(part.pins) > 30:
        return {}
    found = {}
    for pin in part.pins:
        match = next(filter(None, map(_LINE.fullmatch, sorted(c.pin_tokens(part, pin)))), None)
        if match and (net := c.net(part, pin)) and not c.is_rail(net):
            found.setdefault(match[1] or f"DAT{match[2]}", (pin, net))
    return found if len(found) == 5 else {}


def _is_pulled(c: Circuit, card: Part, net: str) -> bool | None:
    """Whether a resistor pulls the line up; None if that or the host cannot be told."""
    line = {n for n in c.joined(net, 1000) if not c.is_rail(n)}
    parts = {p.ref: p for n in line for p, _ in c.on(n) if p.ref != card.ref}
    hosts = [p for p in parts.values() if c.kind(p) == "U"]
    if len(hosts) != 1 or not _CONTROLLER.search(identity(hosts[0])):
        return None
    if any(c.kind(p) not in {"U", "R", "C", "D", "TP"} for p in parts.values()):
        return None
    return any(
        far not in line and not names.is_ground(far)
        for n in line
        for _, far in c.neighbours(n, "R")
    )


@rule("sd-pullup-missing", "SD card line has no pull-up", "warning")
def sd_pullup_missing(c: Circuit):
    for card in c.of_kind("J", "U"):
        lines = _card_lines(c, card)
        pulled = {name: _is_pulled(c, card, net) for name, (_, net) in lines.items()}
        if not lines or None in pulled.values() or (pulled["CMD"] and pulled["DAT0"]):
            continue
        missing = sorted(name for name, found in pulled.items() if not found)
        spots = [at(card, *lines[name]) for name in missing]
        nets = [lines[name][1] for name in missing]
        absent = sorted(
            {p.ref for n in nets for p, _ in c.on_with_dnp(n) if p.dnp and c.kind(p) == "R"}
        )
        rail = c.supply_net(card)
        fix = None
        if rail and not absent:
            fix = Fix(
                summary=f"Add a 47k pull-up to {rail} on {', '.join(missing)}",
                edits=[c.new_part("R", "47k", rail, net) for net in nets],
            )
        yield Hit(
            title=f"{card.ref} has no pull-up on {', '.join(missing)}",
            detail=(
                "The SD specification asks the host for 10k to 100k pull-ups on the command and "
                "data lines, so that they do not float while neither side drives them. Without "
                "them the card may not start or may fail now and then. The controller's own "
                "pull-ups can stand in only if the firmware turns them on."
                + (f" {', '.join(absent)} would do it but is marked DNP." if absent else "")
            ),
            locations=spots,
            evidence=[c.cite_net(net) for net in nets],
            confidence=0.65 if absent else 0.75,
            fix=fix,
        )
