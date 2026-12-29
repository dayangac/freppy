from __future__ import annotations

from collections.abc import Iterator

from ..models import Cite, Finding, Location, Severity
from . import names
from .circuit import Circuit, Conn, at
from .kinds import is_other


def gaps(c: Circuit) -> Iterator[Finding]:
    """What the rules cannot see here because the design's names or parts are not recognised."""
    wired = {p.ref: sum(c.net(p, pin) is not None for pin in p.pins) for p in c.parts}
    unknown = [p for p in c.of_kind("?") if wired[p.ref] >= 2 and not is_other(p)]
    if unknown:
        refs = _listed([p.ref for p in unknown])
        yield _gap(
            "parts-not-recognised",
            f"The checks do not know what kind of part {refs} {_is(unknown)}",
            "Neither the symbol, footprint, pins, value nor reference tells. Rules for chips, "
            "capacitors, resistors and so on skip these parts, and may skip the nets they are on. "
            "A usual reference such as U1, C1 or R1 helps.",
            [at(p) for p in unknown],
            [c.cite_part(p) for p in unknown[:5]],
        )
    chips = [p for p in [*c.of_kind("U"), *unknown] if wired[p.ref] >= 3]
    if not chips:
        return
    if not any(map(names.is_ground, c.net_names)):
        pins = [(p, q) for p in chips for q in p.pins if names.is_ground_pin(c.pin_name(p, q))]
        yield _rail_gap(c, "ground", "GND, AGND or VSS", pins)
    if not any(names.supply(n)[0] for n in c.net_names):
        pins = [(p, q) for p in chips for q in p.pins if names.is_power_pin(c.pin_name(p, q))]
        yield _rail_gap(c, "supply", "+3V3, 5V, VCC or VBAT", pins)


def _rail_gap(c: Circuit, what: str, usual: str, pins: list[Conn]) -> Finding:
    wired = [(p, q, net) for p, q in pins if (net := c.net(p, q))]
    nets = sorted({net for _, _, net in wired})
    where = f" Its chips have their {what} pins on {_listed(nets)}." if nets else ""
    return _gap(
        f"{what}-not-recognised",
        f"No net in this design is recognised as {'a supply' if what == 'supply' else what}",
        f"No net has a usual {what} name such as {usual}.{where} Rules that need to know the "
        f"{what} found nothing here, which does not mean that nothing is wrong.",
        [at(p, q, net) for p, q, net in wired],
        [c.cite_net(net) for net in nets[:5]],
    )


def _gap(
    rule: str, title: str, detail: str, locations: list[Location], evidence: list[Cite]
) -> Finding:
    return Finding(
        id=rule,
        rule=rule,
        severity=Severity.info,
        title=title,
        detail=detail,
        locations=locations,
        evidence=evidence or [Cite(source="design", quote="names of all nets")],
        is_gap=True,
    )


def _is(items: list) -> str:
    return "is" if len(items) == 1 else "are"


def _listed(found: list[str]) -> str:
    shown = ", ".join(found[:12])
    return f"{shown} and {len(found) - 12} more" if len(found) > 12 else shown
