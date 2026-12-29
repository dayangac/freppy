from __future__ import annotations

import re

from ..checks.circuit import Circuit
from ..checks.names import is_ground
from ..checks.values import capacitance, farads, ohms, resistance
from ..models import Design, Finding, Pad, Part, PartFacts
from .slices import clean

MAX_PADS = 40
_PIN_RULES = {"review.pinout", "review.polarity", "review.footprint"}
_VALUE_RULES = {
    f"review.{t}" for t in ("value", "logic_level", "voltage_limit", "current", "clock", "power")
}
_PULL_RULES = {"review.pull_resistor", "review.strap_or_reset", "review.enable"}
_CAP_RULES = {"review.decoupling", "review.missing_part"}
_WIRING_RULES = {f"review.{t}" for t in ("power", "ground", "swapped_signal", "other")}
# Kinds whose pin numbers mean nothing without the footprint.
_NUMBERED = {"JP", "SW", "Q", "D"}


def _stated(text: str, value: float) -> bool:
    """Whether the claim already gives this number, so that repeating it says nothing new."""
    found = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
    return any(abs(n - value) <= 0.02 * abs(value) for n in found)


def _library_pads(footprint: str) -> list[Pad]:
    """The pads of an installed library footprint, for a design without a board."""
    # Imported here because the parts package imports this one.
    from ..parts import PartError, load_part

    library, colon, _ = footprint.partition(":")
    if not colon or library == "legacy" or "#" in footprint or footprint.endswith(".kicad_mod"):
        return []
    try:
        return load_part(footprint).pads
    except (PartError, OSError, ValueError):
        return []


class Workings:
    """What code can work out for a claim that a reader of the netlist did not see."""

    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self._design = design
        self._circuit = Circuit(design, facts)

    def of(self, finding: Finding) -> list[str]:
        nets = dict.fromkeys(self._nets(finding))
        text = f"{finding.title} {finding.detail}"
        out = self._pads(finding) if finding.rule in _PIN_RULES | _WIRING_RULES else []
        if finding.rule in _VALUE_RULES:
            out += [line for net in nets for line in (*self._divider(net, text), *self._load(net))]
        if finding.rule in _PULL_RULES:
            # A resistor that the claim itself speaks of is no news.
            known = {x.ref for x in finding.locations} | set(re.findall(r"\w+", text))
            out += [line for net in nets for line in self._pulls(net, known)]
        if finding.rule in _CAP_RULES and re.search(
            r"decoupl|bypass|capacitor", text, re.IGNORECASE
        ):
            out += [line for net in nets for line in self._caps(net)]
        return list(dict.fromkeys(out))

    def _nets(self, finding: Finding) -> list[str]:
        out = []
        for x in finding.locations:
            part = self._design.part(x.ref) if x.ref else None
            pin = part.pin(x.pin) if part and x.pin else None
            net = pin.net if pin else None if part else x.net
            if net and not is_ground(net):
                out.append(net)
        return out

    def _pads(self, finding: Finding) -> list[str]:
        out = []
        for ref in dict.fromkeys(x.ref for x in finding.locations if x.ref):
            part = self._design.part(ref)
            if part and (finding.rule in _PIN_RULES or self._circuit.kind(part) in _NUMBERED):
                out += self._table(part)
        return out

    def _table(self, part: Part) -> list[str]:
        pads = self._circuit.pads.get(part.ref) or _library_pads(part.footprint or "")
        pads = [p for p in pads if p.number]
        if len(pads) < 3 or len(pads) > MAX_PADS:
            return []
        names = {p.number: clean(p.name) for p in part.pins}
        x, y = pads[0].x, pads[0].y
        rows = [
            f"{clean(p.number)} {names.get(p.number) or '-'} ({p.x - x:.2f}, {p.y - y:.2f})"
            for p in pads
        ]
        where = f"{part.ref} pads on the footprint {clean(part.footprint or '')}"
        return [f"{where}, as number, pin name, place in mm from the first: {'; '.join(rows)}"]

    def _divider(self, net: str, text: str) -> list[str]:
        ends = self._circuit.neighbours(net, "R")
        low = [p for p, far in ends if is_ground(far)]
        high = [(p, far) for p, far in ends if not is_ground(far)]
        if len(low) != 1 or len(high) != 1:
            return []
        (top, source), bottom = high[0], low[0]
        a, b = resistance(top.value), resistance(bottom.value)
        if not a or not b:
            return []
        ratio, volts = b / (a + b), self._circuit.volts(source)
        shown = f"{top.ref} {ohms(a)} from {clean(source)} and {bottom.ref} {ohms(b)} to ground"
        if volts:
            if _stated(text, volts * ratio):
                return []
            return [f"{clean(net)}: {shown} give {volts * ratio:.3g} V from {volts:g} V"]
        return [f"{clean(net)}: {shown} pass on {ratio:.3g} of the voltage"]

    def _load(self, net: str) -> list[str]:
        for crystal, far in self._circuit.neighbours(net, "X"):
            caps = [
                [
                    c
                    for p, end in self._circuit.neighbours(side, "C")
                    if is_ground(end) and (c := capacitance(p.value))
                ]
                for side in (net, far)
            ]
            if all(len(c) == 1 for c in caps):
                a, b = caps[0][0], caps[1][0]
                return [f"{crystal.ref}: its capacitors in series are {farads(a * b / (a + b))}"]
        return []

    def _pulls(self, net: str, known: set[str | None]) -> list[str]:
        return [
            f"{part.ref} {clean(part.value)} is fitted from {clean(net)} to {clean(far)}"
            for part, far in self._circuit.neighbours(net, "R")
            if part.ref not in known and self._circuit.is_rail(far)
        ]

    def _caps(self, net: str) -> list[str]:
        found = [p for p, far in self._circuit.neighbours(net, "C") if is_ground(far)]
        if not found:
            return []
        shown = ", ".join(f"{p.ref} {clean(p.value)}" for p in found[:20])
        return [f"Capacitors fitted from {clean(net)} to ground: {shown}"]
