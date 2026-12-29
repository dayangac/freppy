from __future__ import annotations

import math
import re
from collections import defaultdict
from functools import cached_property

from ..models import Cite, Design, EditOp, Location, Pad, Part, PartFacts, Pin, PinFact
from . import names, values

Conn = tuple[Part, Pin]

_KIND_BY_REF = {
    "R": "R", "C": "C", "L": "L", "FB": "FB", "D": "D", "LED": "D", "Q": "Q", "U": "U", "IC": "U",
    "J": "J", "P": "J", "CN": "J", "CON": "J", "X": "X", "Y": "X", "F": "F", "RN": "RN", "TP": "TP",
    "H": "H", "JP": "JP", "SW": "SW", "BT": "BT",
}  # fmt: skip
_KIND_BY_LIB = [
    (re.compile(r"Device:R(?:_Small|_US|_Small_US)?$|resistor$", re.IGNORECASE), "R"),
    (re.compile(r"Device:C(?:_|$)|capacitor$", re.IGNORECASE), "C"),
    (re.compile(r"Device:(?:L_)?Ferrite", re.IGNORECASE), "FB"),
    (re.compile(r"Device:L(?:_|$)|inductor$", re.IGNORECASE), "L"),
    (
        re.compile(r"Device:(?:LED|D)(?:_|$)|^Diode:|^LED:|(?:_|^)(?:led|diode)$", re.IGNORECASE),
        "D",
    ),
    (re.compile(r"Device:(?:Poly)?fuse|fuse$", re.IGNORECASE), "F"),
    (re.compile(r"Device:(?:Crystal|Resonator)|crystal$", re.IGNORECASE), "X"),
    (re.compile(r"TestPoint", re.IGNORECASE), "TP"),
    (re.compile(r"^simple_(?:mosfet|transistor)$"), "Q"),
    (re.compile(r"^simple_(?:pin_header|connector)$"), "J"),
    (re.compile(r"^Connector", re.IGNORECASE), "J"),
    (re.compile(r"(?:^|:|_)Module(?:_|:)", re.IGNORECASE), "U"),
    (re.compile(r"^Oscillator:", re.IGNORECASE), "U"),
    (re.compile(r"R_(?:Pack|Network)", re.IGNORECASE), "RN"),
    (re.compile(r"^Transistor_|Device:Q_", re.IGNORECASE), "Q"),
    (
        re.compile(
            r"^(?:MCU|Sensor|Interface|Regulator|Amplifier|Memory|Driver|RF)_", re.IGNORECASE
        ),
        "U",
    ),
]


def extent(pad: Pad) -> tuple[list[tuple[float, float]], float]:
    """Points on the pad's copper and a radius around them that is also copper."""
    if not pad.polygons:
        return [(pad.x, pad.y)], min(pad.width, pad.height) / 2
    cos, sin = math.cos(math.radians(pad.rotation)), math.sin(math.radians(pad.rotation))
    corners = [
        (pad.x + x * cos + y * sin, pad.y - x * sin + y * cos)
        for polygon in pad.polygons
        for x, y in polygon
    ]
    return [(pad.x, pad.y), *corners], 0.0


class Circuit:
    """Indexes over a design. Parts marked DNP are absent from every electrical lookup."""

    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self.design = design
        self.facts = facts
        self.all_parts = [p for p in design.parts if not p.ref.startswith("#")]
        self.parts = [p for p in self.all_parts if not p.dnp]
        self._refs = {p.ref for p in design.parts}
        self._nets: dict[str, list[Conn]] = defaultdict(list)
        self._every: dict[str, list[Conn]] = defaultdict(list)
        self._net_of: dict[tuple[str, str], str] = {}
        self._taken = {n.name for n in design.nets}
        self._taken |= {pin.net for p in design.parts for pin in p.pins if pin.net}
        by_ref = {p.ref: p for p in self.all_parts}
        links = [(n.name, node.ref, node.pin) for n in design.nets for node in n.nodes]
        links += [(pin.net, p.ref, pin.number) for p in self.all_parts for pin in p.pins if pin.net]
        for net, ref, number in links:
            part = by_ref.get(ref)
            pin = part.pin(number) if part else None
            if part is None or pin is None or (ref, number) in self._net_of:
                continue
            self._net_of[ref, number] = net
            self._every[net].append((part, pin))
            if not part.dnp:
                self._nets[net].append((part, pin))

    @cached_property
    def pads(self) -> dict[str, list[Pad]]:
        found: dict[str, list[Pad]] = defaultdict(list)
        for pad in self.design.board.pads if self.design.board else []:
            # Paste apertures and bare holes connect nothing.
            if any(layer.endswith(".Cu") for layer in pad.layers):
                found[pad.ref].append(pad)
        return found

    @cached_property
    def has_usb(self) -> bool:
        return any(
            re.search(r"usb", f"{p.lib_id} {p.value} {p.footprint}", re.IGNORECASE)
            for p in self.all_parts
            if self.kind(p) == "J"
        )

    @cached_property
    def has_negative_rail(self) -> bool:
        return any(names.supply(n)[0] and not self.is_positive(n) for n in self._every)

    @property
    def net_names(self) -> list[str]:
        return sorted(self._every)

    def on(self, net: str | None) -> list[Conn]:
        return self._nets.get(net, []) if net else []

    def on_with_dnp(self, net: str | None) -> list[Conn]:
        return self._every.get(net, []) if net else []

    def net(self, part: Part, pin: Pin) -> str | None:
        net = self._net_of.get((part.ref, pin.number))
        return None if names.is_unconnected(net) else net

    def kind(self, part: Part) -> str:
        for pattern, kind in _KIND_BY_LIB:
            if part.lib_id and pattern.search(part.lib_id):
                return kind
        match = re.match(r"([A-Za-z]+)\d", part.ref)
        kind = _KIND_BY_REF.get(match[1].upper(), "?") if match else "?"
        return "U" if kind == "?" and part.lib_id == "simple_chip" else kind

    def of_kind(self, *kinds: str) -> list[Part]:
        return [p for p in self.parts if self.kind(p) in kinds]

    def chips(self, net: str | None) -> list[Conn]:
        return [(p, pin) for p, pin in self.on(net) if self.kind(p) == "U"]

    def across(self, part: Part, net: str) -> str | None:
        """The other net of a two-pin part."""
        if len(part.pins) != 2:
            return None
        return next((n for pin in part.pins if (n := self.net(part, pin)) != net), None)

    def neighbours(self, net: str, *kinds: str) -> list[tuple[Part, str]]:
        """Two-pin parts of these kinds on the net, with the net on their far side."""
        found = {}
        for part, _ in self.on(net):
            if self.kind(part) in kinds and (far := self.across(part, net)):
                found[part.ref] = (part, far)
        return [found[ref] for ref in sorted(found)]

    def shorted_net(self, part: Part) -> str | None:
        """The one net a two-pin part, or every connected pin of a switch, sits on."""
        nets = [net for pin in part.pins if (net := self.net(part, pin))]
        if len(nets) < 2 or len(set(nets)) > 1:
            return None
        return nets[0] if len(part.pins) == 2 or self.kind(part) == "SW" else None

    def shorted_resistors(self, *nets: str | None) -> list[str]:
        """Resistors bypassed on these nets; 0R links are left out."""
        return [
            p.ref
            for p in self.of_kind("R")
            if (net := self.shorted_net(p)) and net in nets and values.resistance(p.value) != 0
        ]

    def is_short(self, part: Part, limit: float) -> bool:
        if self.kind(part) == "FB":
            return True
        ohm = values.resistance(part.value) if self.kind(part) == "R" else None
        return ohm is not None and ohm <= limit

    def joined(self, net: str, limit: float) -> set[str]:
        """Nets reached through ferrites and resistors up to `limit` ohms, not through a rail."""
        seen, queue = {net}, [net]
        while queue:
            current = queue.pop()
            if current != net and self.is_rail(current):
                continue
            for part, far in self.neighbours(current, "R", "FB"):
                if far not in seen and self.is_short(part, limit):
                    seen.add(far)
                    queue.append(far)
        return seen

    def is_rail(self, net: str | None) -> bool:
        return names.is_ground(net) or names.supply(net)[0]

    def volts(self, net: str | None) -> float | None:
        """Rail voltage from its name, or from a rail feeding it through a ferrite or 0R link."""
        if not net:
            return None
        if names.is_ground(net):
            return 0.0
        if (own := self._named_volts(net)) is not None:
            return own
        found = {self._named_volts(n) for n in self.joined(net, 0.0) - {net}} - {None}
        return found.pop() if len(found) == 1 else None

    def _named_volts(self, net: str) -> float | None:
        # VBUS also names motor and DC-link buses, so it means 5 V only next to a USB connector.
        if names.leaf(net).upper().lstrip("+") in {"VBUS", "USB_VBUS", "VUSB"}:
            return 5.0 if self.has_usb else None
        return names.supply(net)[1]

    def is_positive(self, net: str | None) -> bool:
        if not names.supply(net)[0]:
            return False
        volts = names.supply(net)[1]
        negative = names.leaf(net or "").startswith("-") or "VEE" in (net or "").upper()
        return volts > 0 if volts is not None else not negative

    def pin_fact(self, part: Part, pin: Pin) -> PinFact | None:
        facts = self.facts.get(part.ref)
        return next((f for f in facts.pins if f.number == pin.number), None) if facts else None

    def direction(self, part: Part, pin: Pin) -> str | None:
        """Datasheet direction when known, otherwise the symbol's electrical type."""
        fact = self.pin_fact(part, pin)
        if fact and fact.direction:
            return fact.direction
        etype = pin.etype
        if etype in {"power_in", "power_out"}:
            return "power"
        return etype if etype in {"input", "output", "bidirectional", "passive"} else None

    def partly_note(self, part: Part) -> str:
        """A caution when some rows of the part's pin table could not be verified."""
        facts = self.facts.get(part.ref)
        if not facts or not facts.partly_verified:
            return ""
        return f" The pin table of {part.ref} was only partly verified, so check it by hand."

    def mark_note(self, *conns: Conn) -> str:
        """Says which pins the designer marked no-connect. Wiring and datasheet outrank the mark."""
        marked = [f"{part.ref} pin {pin.number}" for part, pin in conns if pin.no_connect]
        if not marked:
            return ""
        verb = "is" if len(marked) == 1 else "are"
        return f" {', '.join(marked)} {verb} marked no-connect in the schematic."

    def pin_name(self, part: Part, pin: Pin) -> str:
        """Datasheet name when known, otherwise the symbol's name."""
        fact = self.pin_fact(part, pin)
        return fact.name if fact and fact.name else pin.name

    def pin_tokens(self, part: Part, pin: Pin) -> set[str]:
        fact = self.pin_fact(part, pin)
        return names.tokens(pin.name) | (names.tokens(fact.name) if fact else set())

    def supply_net(self, part: Part) -> str | None:
        """The one positive rail a chip runs from, or None if there are several."""
        found = {
            net
            for pin in part.pins
            if names.is_power_pin(self.pin_name(part, pin))
            and self.is_positive(net := self.net(part, pin))
        }
        return found.pop() if len(found) == 1 else None

    def ground_net(self, *parts: Part) -> str | None:
        found = {n for p in parts for pin in p.pins if names.is_ground(n := self.net(p, pin))}
        return found.pop() if len(found) == 1 else None

    def only_ground(self) -> str | None:
        """The board's ground net, or None when it has several."""
        found = [n for n in self._nets if names.is_ground(n)]
        return found[0] if len(found) == 1 else None

    def distance(self, a: Pad, b: Pad) -> float:
        """Rough gap between two pads in mm, never larger than the gap between their centres."""
        (left, left_radius), (right, right_radius) = extent(a), extent(b)
        gap = min(math.dist(p, q) for p in left for q in right)
        return max(0.0, gap - left_radius - right_radius)

    def pads_of(self, part: Part, number: str) -> list[Pad]:
        return [p for p in self.pads.get(part.ref, []) if p.number == number]

    def new_part(self, kind: str, value: str, first: str, second: str) -> EditOp:
        """An `add_part` edit for a two-pin part; its footprint copies one already in use."""
        number = 1
        while f"{kind}{number}" in self._refs:
            number += 1
        ref = f"{kind}{number}"
        self._refs.add(ref)
        like = next((p for p in self.of_kind(kind) if p.footprint and len(p.pins) == 2), None)
        part = Part(
            ref=ref,
            value=value,
            lib_id=f"Device:{kind}",
            footprint=like.footprint if like else None,
            pins=[
                Pin(number="1", etype="passive", net=first),
                Pin(number="2", etype="passive", net=second),
            ],
        )
        return EditOp(op="add_part", ref=ref, value=value, footprint=part.footprint, part=part)

    def new_net(self, base: str) -> str:
        name, number = base, 1
        while name in self._taken:
            number += 1
            name = f"{base}_{number}"
        self._taken.add(name)
        return name

    def cite_net(self, net: str | None) -> Cite:
        conns = self.on_with_dnp(net)
        shown = [f"{p.ref}.{pin.number}{' (DNP)' if p.dnp else ''}" for p, pin in conns[:12]]
        more = f" and {len(conns) - 12} more" if len(conns) > 12 else ""
        return Cite(source="design", quote=f"net {net}: {', '.join(shown) or 'no pins'}{more}")

    def cite_part(self, part: Part) -> Cite:
        pins = ", ".join(
            f"{pin.number}{f' ({pin.name})' if pin.name.strip('~') else ''} on "
            f"{self.net(part, pin) or 'nothing'}"
            for pin in part.pins[:12]
        )
        return Cite(source="design", quote=f"{part.ref} {part.value}: {pins}")


def at(part: Part, pin: Pin | None = None, net: str | None = None) -> Location:
    return Location(ref=part.ref, pin=pin.number if pin else None, net=net)
