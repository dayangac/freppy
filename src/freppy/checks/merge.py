from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..models import Finding
from . import names

# Kinds are the review topics, plus a few that only rules report.
_KINDS = {
    "control-pin-inactive": "enable strap_or_reset pull_resistor",
    "crystal-load": "clock value missing_part",
    "crystal-pads": "clock pinout footprint",
    "crystal-pin-grounded": "clock pinout ground",
    "decoupling-far": "decoupling layout",
    "decoupling-missing": "decoupling missing_part",
    "feedback-divider": "value",
    "feedback-tied": "value missing_part",
    "i2c-pullup-missing": "pull_resistor missing_part",
    "input-undriven": "swapped_signal undriven",
    "led-no-resistor": "current missing_part",
    "net-function-mismatch": "function pinout swapped_signal",
    "net-name-typo": "unconnected",
    "output-capacitor-missing": "decoupling missing_part",
    "output-contention": "swapped_signal contention",
    "package-mismatch": "footprint",
    "pair-crossed": "swapped_signal pinout",
    "pin-lacks-function": "function pinout",
    "pin-pad-mismatch": "footprint pinout",
    "pinout-mismatch": "pinout footprint",
    "polarity-reversed": "polarity",
    "power-pin-wrong-rail": "power ground pinout",
    "required-level-floating": "enable strap_or_reset pull_resistor power ground unconnected",
    "sd-pullup-missing": "pull_resistor missing_part",
    "serial-reversed": "swapped_signal",
    "shorted-part": "shorted current power other",
    "signal-above-supply": "voltage_limit logic_level",
    "supply-marked-unused": "power unconnected",
    "supply-voltage-limit": "voltage_limit power",
    "track-too-thin": "current layout",
    "transceiver-in-standby": "enable strap_or_reset pull_resistor",
    "uart-not-crossed": "swapped_signal",
    "contact-spacing": "high_voltage",
    "mains-not-checked": "high_voltage",
    "voltage-not-known": "high_voltage",
    "voltage-spacing": "high_voltage layout",
    "usb-c-cc": "pull_resistor missing_part value",
    "usb-data-swapped": "swapped_signal",
    "kicad-happy/AM-001": "voltage_limit",
    "kicad-happy/CC-001": "current layout",
    "kicad-happy/DA-001": "decoupling",
    "kicad-happy/LR-001": "current missing_part",
    "kicad-happy/NT-001": "unconnected",
    "kicad-happy/OV-001": "voltage_limit",
    "kicad-happy/PR-001": "pull_resistor missing_part",
    "kicad-happy/PU-001": "pull_resistor missing_part",
    "kicad-happy/SP-001": "shorted",
    "kicad-happy/TW-001": "current layout",
    "kicad-happy/VM-001": "logic_level",
    "kicad-happy/XT-001": "clock missing_part",
    "kicad-happy/XV-003": "footprint",
}


@dataclass(frozen=True)
class FaultKey:
    kinds: frozenset[str]
    parts: frozenset[str]
    pins: frozenset[tuple[str, str]]
    nets: frozenset[str]


def fault_key(finding: Finding) -> FaultKey:
    """What a finding is about, in terms shared by every origin."""
    topic = finding.rule.removeprefix("review.")
    places = finding.locations
    return FaultKey(
        kinds=frozenset(_KINDS.get(finding.rule, topic).split()),
        parts=frozenset(x.ref for x in places if x.ref),
        pins=frozenset((x.ref, x.pin) for x in places if x.ref and x.pin),
        # Tools disagree on sheet paths and case.
        nets=frozenset(names.leaf(x.net).upper() for x in places if x.net),
    )


def same_fault(a: Finding, b: Finding) -> bool:
    """Same kind of fault at the same place. One finding may name more places than the other."""
    left, right = fault_key(a), fault_key(b)
    if not left.kinds & right.kinds:
        return False
    if left.nets and right.nets and not left.nets & right.nets:
        return False
    if not left.parts or not right.parts:
        return bool(left.nets & right.nets)
    for ref in left.parts & right.parts:
        ours, theirs = ({pin for r, pin in key.pins if r == ref} for key in (left, right))
        if not ours or not theirs or ours & theirs:
            return True
    return False


_NO_PAD = re.compile(r"No pad found for pin (\S+)")


def missing_pads(finding: Finding) -> frozenset[tuple[str, str]]:
    """The (ref, pin) pairs a finding reports as having no pad, or an empty set."""
    refs = {loc.ref for loc in finding.locations if loc.ref}
    # The same rule also reports pads without a symbol pin, which is a different fault.
    if finding.rule == "pin-pad-mismatch" and "has no symbol pin" not in finding.title:
        return frozenset((loc.ref, loc.pin) for loc in finding.locations if loc.ref and loc.pin)
    # KiCad gives the pin only in the text.
    match = _NO_PAD.search(finding.title) if finding.rule.startswith("parity_") else None
    return frozenset({(refs.pop(), match[1])}) if match and len(refs) == 1 else frozenset()


def absorbed(native: Iterable[Finding], checks: Iterable[Finding]) -> dict[str, str]:
    """Native findings that a check already reports: {native id: check id}."""
    owner = {pad: check.id for check in checks for pad in missing_pads(check)}
    found = {}
    for finding in native:
        pads = missing_pads(finding)
        owners = {owner.get(pad) for pad in pads}
        if pads and len(owners) == 1 and None not in owners:
            found[finding.id] = owners.pop()
    return found
