from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from ...models import Part, Pin, PinFact
from .. import names, values
from ..circuit import Circuit, at
from ..kinds import has_prefix
from ..registry import Hit, rule
from .buses import ROUTABLE, identity, usb_side

_ANALOG = re.compile(r"ADC|\bAIN|\bAN\d|\bA\d+\b|ANALOG|COMP\d*_?IN|OPAMP", re.IGNORECASE)
_CAN = re.compile(r"CAN|TWAI", re.IGNORECASE)
_USB = re.compile(r"USB|OTG|\bD[PM+-]|\bUD[PM]", re.IGNORECASE)
_CLOCK = re.compile(r"OSC|XTAL|\bX(?:IN|OUT|I|O|C)?\d?\b|CLK_?IN|32K|HSE|LSE", re.IGNORECASE)
_PULSES = re.compile(
    r"TIM\d|PWM|TCC?\d|MOSI|SPI|I2S|SAI|PIO|RMT|FLEXIO|\bOC\d|TIMER", re.IGNORECASE
)
_ADDRESSABLE = re.compile(r"WS28\d\d|SK68\d\d|APA10[46]|NEOPIXEL", re.IGNORECASE)
_BATTERY = re.compile(r"V?BATT?\d?|VIN|\+?BATT")


@dataclass(frozen=True)
class Need:
    what: str
    pattern: re.Pattern[str]
    because: str
    confidence: float


def _text(pin: Pin | None, fact: PinFact) -> str:
    found = [pin.name if pin else "", fact.name, *fact.alternates]
    # PDF text can hold stray spaces inside a name, so search it without them too.
    return " ".join([*found, *("".join(x.split()) for x in found if " " in x)])


def _analog(c: Circuit, net: str) -> Need | None:
    for near in sorted(c.joined(net, 1000)):
        if c.is_rail(near):
            continue
        legs = c.neighbours(near, "R", "?")
        for part, pin in c.on(near):
            text = f"{part.lib_id} {part.value}"
            ends = [c.net(part, p) for p in part.pins if p.number != pin.number]
            if (
                (
                    re.search(r"potentiometer|trimmer", text, re.IGNORECASE)
                    or has_prefix(part.ref, "RV")
                )
                and len(part.pins) == 3
                and pin.number == "2"
                and sum(map(names.is_ground, ends)) == 1
            ):
                return Need("analog input", _ANALOG, f"the wiper of {part.ref}", 0.85)
            if re.search(r"thermistor|\bNTC|\bPTC", text, re.IGNORECASE) and any(
                other.ref != part.ref and c.is_rail(far) for other, far in legs
            ):
                return Need("analog input", _ANALOG, f"the thermistor divider at {part.ref}", 0.85)
            fact = c.pin_fact(part, pin)
            sheet = fact.function if fact and fact.direction == "output" and fact.cite else ""
            if re.search(r"analog(?:ue)? (?:voltage )?output", sheet, re.IGNORECASE):
                source = f"the analog output of {part.ref}"
                return Need("analog input", _ANALOG, source, 0.85)
        low = [p for p, far in legs if names.is_ground(far)]
        high = [
            (p, far)
            for p, far in legs
            if _BATTERY.fullmatch(names.unnumbered(names.leaf(far)).upper())
        ]
        if len(low) == 1 and len(high) == 1:
            ohms = [values.resistance(p.value) for p in (low[0], high[0][0])]
            if all(o and o >= 1000 for o in ohms):
                source = f"the {high[0][1]} divider {high[0][0].ref} and {low[0].ref}"
                return Need("analog input", _ANALOG, source, 0.7)
    return None


def _digital(c: Circuit, part: Part, net: str) -> Iterator[Need]:
    any_pin = ROUTABLE.search(
        f"{identity(part)} {c.facts[part.ref].mpn if part.ref in c.facts else ''}"
    )
    for near in sorted(c.joined(net, 1000)):
        for other, pin in c.on(near):
            if other.ref == part.ref:
                continue
            found = c.pin_tokens(other, pin)
            if c.kind(other) == "J" and usb_side(c, (other, pin)):
                yield Need("USB data", _USB, f"{other.ref} {pin.name}", 0.85)
            passive = not any(c.is_positive(c.net(other, p)) for p in other.pins)
            if c.kind(other) == "X" and near == net and len(other.pins) in {2, 4} and passive:
                yield Need("oscillator", _CLOCK, f"crystal {other.ref}", 0.85)
            if any_pin:
                continue
            bus = {t for p in other.pins for t in c.pin_tokens(other, p)}
            if {"CANH", "CANL"} <= bus and found & {"TXD", "RXD", "TX", "RX", "D", "R"}:
                yield Need("CAN", _CAN, f"CAN transceiver {other.ref} {pin.name}", 0.9)
            if _ADDRESSABLE.search(f"{other.value} {other.mpn} {other.lib_id}") and found & {
                "DIN",
                "DI",
            }:
                yield Need("timer or SPI output", _PULSES, f"the data input of {other.ref}", 0.6)


def _symbol_table(c: Circuit, part: Part) -> dict[str, PinFact]:
    """Alternates drawn in a symbol, unless it lists them for only a few of its pins."""
    # The routable parts leave out functions that any pin can have.
    if ROUTABLE.search(identity(part)):
        return {}
    drawn = c.functions(part).pins
    signals = [p for p in part.pins if p.etype == "bidirectional" or p.number in drawn]
    if len(drawn) < 4 or 2 * len(drawn) < len(signals):
        return {}
    return {
        p.number: PinFact(number=p.number, name=p.name, alternates=drawn[p.number])
        for p in signals
        if p.number in drawn
    }


def function_table(c: Circuit, part: Part) -> tuple[dict[str, PinFact], str]:
    """Pins with a complete function list, and where it comes from: "datasheet" or a symbol."""
    facts = c.facts.get(part.ref)
    table = {f.number: f for f in facts.pins if f.cite and f.alternates} if facts else {}
    if table:
        return table, "datasheet"
    table = _symbol_table(c, part)
    return table, c.functions(part).origin if table else ""


@rule("pin-lacks-function", "Controller pin lacks the needed function", "error")
def pin_lacks_function(c: Circuit):
    for part in c.of_kind("U"):
        facts = c.facts.get(part.ref)
        table, origin = function_table(c, part)
        from_symbol = origin != "datasheet"
        weak = from_symbol or facts.partly_verified
        for pin in part.pins:
            net, fact = c.net(part, pin), table.get(pin.number)
            if not fact or not net or c.is_rail(net):
                continue
            needs = [*filter(None, [_analog(c, net)]), *_digital(c, part, net)]
            for need in needs:
                if need.pattern.search(f"{_text(pin, fact)} {fact.function}"):
                    continue
                able = [
                    f for f in table.values() if need.pattern.search(_text(part.pin(f.number), f))
                ]
                # If no pin lists it, the extraction left this function out.
                if not able:
                    continue
                free = [f for f in able if (p := part.pin(f.number)) and not c.net(part, p)]
                hint = ", ".join(f"{f.number} ({f.name})" for f in (free or able)[:5])
                yield Hit(
                    title=f"{part.ref} pin {pin.number} ({fact.name}) has no {need.what} function",
                    detail=(
                        f"It connects to {need.because}, which needs {need.what}. The {origin} "
                        f"gives this pin only: {', '.join(fact.alternates[:12])}. "
                        f"{'Free pins' if free else 'Pins'} with that function: {hint}.{c.partly_note(part)}"
                    ),
                    locations=[at(part, pin, net)],
                    evidence=[
                        c.cite_net(net),
                        *filter(None, [fact.cite, (free or able)[0].cite]),
                        *([c.cite_part(part)] if from_symbol else []),
                    ],
                    confidence=min(need.confidence, 0.7) if from_symbol else need.confidence,
                    severity="warning" if need.confidence < 0.8 or weak else "error",
                )
                break
