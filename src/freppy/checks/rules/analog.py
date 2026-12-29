from __future__ import annotations

import re

from ...models import EditOp, Fix, Part, Pin
from .. import names, values
from ..circuit import Circuit, at
from ..registry import Hit, rule

_INTERNAL = re.compile(
    r"(?:internal|integrated|built-?in|on-?chip)[^.]{0,40}(?:load|crystal)", re.IGNORECASE
)
_MCU = re.compile(
    r"STM32|ATMEGA|ATTINY|ATSAM|SAMD|RP2040|RP235|ESP32|ESP8266|NRF5|PIC\d|MSP430|CH32|GD32|LPC\d",
    re.IGNORECASE,
)
# Below this a visible LED carries almost no current even without a resistor.
_LED_VOLTS = 2.0
_BUILT_IN_RESISTOR = re.compile(r"resistor|\b(?:5|12|24)\s?V\b", re.IGNORECASE)


def _stated_load(c: Circuit, part: Part) -> tuple[float | None, list]:
    facts = c.facts.get(part.ref)
    for limit in facts.limits if facts else []:
        if re.search(r"load cap|\bC_?L\b", limit.parameter, re.IGNORECASE):
            load = values.in_unit(limit.typ or limit.max, limit.unit, "F")
            if load:
                return load, [limit.cite] if limit.cite else []
    for key, text in part.fields.items():
        if re.fullmatch(r"cl|load[ _]?cap\w*", key.strip(), re.IGNORECASE):
            return values.capacitance(text), []
    match = re.search(r"(\d+(?:\.\d+)?)\s?pF", part.value, re.IGNORECASE)
    return (float(match[1]) * 1e-12 if match else None), []


@rule("crystal-load", "Crystal load capacitors are missing or wrong", "warning")
def crystal_load(c: Circuit):
    for part in c.of_kind("X"):
        text = f"{part.lib_id} {part.value}"
        pins = [(p, n) for p in part.pins if (n := c.net(part, p)) and not names.is_ground(n)]
        active = any(
            c.is_rail(n) or c.pin_tokens(part, p) & {"VDD", "VCC", "OUT", "EN", "OE", "ST"}
            for p, n in pins
        )
        if re.search(r"oscillator|resonator", text, re.IGNORECASE) or active:
            continue
        if len({n for _, n in pins}) != 2:
            continue
        loads: list[list[tuple[Part, float | None]]] = []
        for _, net in pins[:2]:
            loads.append(
                [
                    (p, values.capacitance(p.value))
                    for near in sorted(c.joined(net, 3000))
                    for p, far in c.neighbours(near, "C")
                    if names.is_ground(far)
                ]
            )
        where = [at(part, p, n) for p, n in pins[:2]]
        evidence = [c.cite_net(n) for _, n in pins[:2]]
        empty = [i for i, found in enumerate(loads) if not found]
        if empty:
            chips = {p.ref for _, n in pins for x in c.joined(n, 3000) for p, _ in c.chips(x)}
            notes = " ".join(
                f"{f.function}. {f.requirement}"
                for ref in chips
                if ref in c.facts
                for f in [*c.facts[ref].pins, *c.facts[ref].requirements]
            )
            unknown = any(c.kind(p) == "?" for _, n in pins for p, _ in c.on(n))
            # Clock chips with a 32 kHz input almost always have the capacitors inside.
            slow = re.search(r"32[.]?768|32k", text, re.IGNORECASE)
            if unknown or not chips or _INTERNAL.search(notes) or (len(empty) == 2 and slow):
                continue
            one = len(empty) == 1
            pin, net = pins[empty[0]]
            yield Hit(
                title=(
                    f"{part.ref} has a load capacitor on only one side; {net} has none"
                    if one
                    else f"{part.ref} has no load capacitors"
                ),
                detail=(
                    "The crystal sees the wrong load, so the oscillator may not start or runs off "
                    "frequency."
                    + ("" if one else " Ignore this if the chip has internal load capacitors.")
                ),
                locations=[at(part, pin, net)] if one else where,
                evidence=evidence,
                confidence=0.85 if one else 0.55,
                # Many chips have the capacitors inside, so two missing ones prove little.
                severity="warning" if one else "info",
                fix=_match_other_side(c, part, net, loads[1 - empty[0]]) if one else None,
            )
            continue
        if any(len(found) != 1 or not found[0][1] for found in loads):
            continue
        (a, ca), (b, cb) = loads[0][0], loads[1][0]
        spots = [at(a), at(b), at(part)]
        if max(ca, cb) >= 1e-9:
            yield Hit(
                title=f"{part.ref} load capacitors {a.ref} and {b.ref} are far too large",
                detail=f"{a.value} and {b.value} are decoupling values. A crystal needs roughly "
                "6 to 40 pF per side and will not start with these.",
                locations=spots,
                evidence=evidence,
                confidence=0.95,
                severity="error",
            )
            continue
        if max(ca, cb) > 1.6 * min(ca, cb):
            yield Hit(
                title=f"{part.ref} load capacitors differ: {a.ref} {a.value}, {b.ref} {b.value}",
                detail="The two sides should normally match. A large difference is usually a wrong "
                "value and shifts the frequency or stops start-up.",
                locations=spots,
                evidence=evidence,
                confidence=0.7,
            )
            continue
        load, cites = _stated_load(c, part)
        if not load:
            continue
        series = ca * cb / (ca + cb)
        low, high = series + 2e-12, series + 7e-12
        if low * 0.85 <= load <= high * 1.15:
            continue
        ideal = 2 * (load - 4e-12)
        yield Hit(
            title=f"{part.ref} needs {values.farads(load)} load but gets about "
            f"{values.farads(round(series + 4e-12, 13))}",
            detail=(
                f"{a.ref} and {b.ref} in series plus 2 to 7 pF of stray capacitance give "
                f"{values.farads(round(low, 13))} to {values.farads(round(high, 13))}. "
                f"About {ideal * 1e12:.0f} pF per side fits. The clock will be off frequency or "
                "may not start."
            ),
            locations=spots,
            evidence=[*evidence, c.cite_part(part), *cites],
            confidence=0.8,
            fix=_retune(a, b, ideal) if a.ref != b.ref and ideal > 3e-12 else None,
        )


def _match_other_side(c: Circuit, crystal: Part, net: str, other: list) -> Fix | None:
    absent = [p for p, _ in c.on_with_dnp(net) if p.dnp]
    if absent or len(other) != 1 or not other[0][1]:
        return None
    twin = other[0][0]
    ground = next((n for pin in twin.pins if names.is_ground(n := c.net(twin, pin))), None)
    if not ground:
        return None
    return Fix(
        summary=f"Add {twin.value} from {net} to {ground}, matching {twin.ref}",
        edits=[c.new_part("C", twin.value, net, ground)],
    )


def _retune(a: Part, b: Part, ideal: float) -> Fix:
    value = values.farads(values.standard(ideal))
    return Fix(
        summary=f"Set {a.ref} and {b.ref} to {value}",
        edits=[EditOp(op="set_value", ref=p.ref, value=value) for p in (a, b)],
    )


def _diode_pins(part: Part) -> tuple[Pin, Pin] | None:
    """Anode and cathode by pin name."""
    if len(part.pins) != 2:
        return None
    named = {}
    for pin in part.pins:
        if found := names.tokens(pin.name) & {"A", "K", "ANODE", "CATHODE", "C"}:
            named["A" if found & {"A", "ANODE"} else "K"] = pin
    return (named["A"], named["K"]) if len(named) == 2 else None


def _is_led(part: Part) -> bool:
    return bool(
        re.search(
            r"(?:\b|_)LED(?:\b|_)", f"{part.lib_id} {part.value} {part.footprint}", re.IGNORECASE
        )
    )


def _reaches(c: Circuit, net: str | None) -> str | None:
    """The rail a net sits on, directly or through one resistor."""
    if not net or c.is_rail(net):
        return net
    others = [p for p, _ in c.on(net)]
    if len(others) != 2:
        return None
    rails = [far for _, far in c.neighbours(net, "R") if c.is_rail(far)]
    return rails[0] if len(rails) == 1 else None


def _swap(c: Circuit, part: Part, a: Pin, b: Pin) -> Fix:
    return Fix(
        summary=f"Turn {part.ref} around",
        edits=[
            EditOp(op="connect", ref=part.ref, pin=a.number, net=c.net(part, b)),
            EditOp(op="connect", ref=part.ref, pin=b.number, net=c.net(part, a)),
        ],
    )


@rule("polarity-reversed", "Polarised part is fitted backwards", "error")
def polarity_reversed(c: Circuit):
    for part in c.of_kind("D", "C"):
        if c.kind(part) == "C":
            polar = re.search(r"C_Polarized|(?:^|:)CP(?:_|$)", part.lib_id or "")
            plus = next((p for p in part.pins if p.name in {"+", "POS", "pos"}), None)
            if polar and not plus:
                plus = part.pin("1")
            minus = next((p for p in part.pins if p is not plus), None)
            if len(part.pins) != 2 or not plus or not minus:
                continue
            high, low = c.net(part, minus), c.net(part, plus)
            if not (c.is_positive(high) and names.is_ground(low)):
                continue
            title = f"{part.ref} positive terminal is on {low} and negative on {high}"
            detail = "A reverse-biased electrolytic or tantalum capacitor leaks, vents or burns."
            fix = _swap(c, part, plus, minus)
            spots = (plus, minus)
        else:
            pins = _diode_pins(part)
            if not pins:
                continue
            anode, cathode = pins
            a, k = c.net(part, anode), c.net(part, cathode)
            spots = pins
            if _is_led(part):
                anode_rail, cathode_rail = _reaches(c, a), _reaches(c, k)
                # An LED with its anode on ground can only light from a negative supply.
                if not names.is_ground(anode_rail) or names.is_ground(cathode_rail):
                    continue
                driven = c.is_positive(cathode_rail) or len(c.on(k)) > 1
                if not driven or c.has_negative_rail:
                    continue
                title = f"{part.ref} is reversed: its anode goes to {anode_rail}"
                detail = f"The cathode is on {k}, so the LED is reverse biased and never lights."
                bypassed = c.shorted_resistors(a, k)
                limited = any(not c.is_rail(net) and c.neighbours(net, "R") for net in (a, k))
                if bypassed:
                    # Moving that resistor back into the path is a design choice, so no fix.
                    fix = None
                    detail += (
                        f" {', '.join(bypassed)} has both pins on one net beside it, so turning "
                        "the LED around alone would leave it without current limiting."
                    )
                elif limited:
                    fix = _swap(c, part, anode, cathode)
                else:
                    # Turned around as it is, it would have no current limiting.
                    fix = _series_resistor(c, part, pins, k, a)
            else:
                if not (c.is_positive(a) and names.is_ground(k)):
                    continue
                fix = _swap(c, part, anode, cathode)
                title = f"{part.ref} shorts {a} to {k}"
                detail = (
                    f"The anode is on {a} and the cathode on {k}, so the diode conducts directly "
                    "across the supply. A clamp or TVS diode goes the other way round."
                )
        yield Hit(
            title=title,
            detail=detail,
            locations=[at(part, p, c.net(part, p)) for p in spots],
            evidence=[c.cite_part(part)],
            confidence=0.93,
            fix=fix,
        )


@rule("led-no-resistor", "LED has no current limiting", "error")
def led_no_resistor(c: Circuit):
    for part in c.of_kind("D"):
        pins = _diode_pins(part)
        extra = " ".join([part.value, *part.fields.values()])
        if not pins or not _is_led(part) or _BUILT_IN_RESISTOR.search(extra):
            continue
        a, k = (c.net(part, p) for p in pins)
        where = [at(part, p, c.net(part, p)) for p in pins]
        # Only a rail of known voltage counts: "VLED" may be a constant-current output.
        if a and k and (c.volts(a) or 0) > _LED_VOLTS and names.is_ground(k):
            sink, confidence = f"{k}", 0.95
        else:
            rail, drive = (a, k) if (c.volts(a) or 0) > _LED_VOLTS else (k, a)
            if not rail or not drive or not (names.is_ground(rail) or c.volts(rail)):
                continue
            others = [(p, q) for p, q in c.on(drive) if p.ref != part.ref and c.kind(p) != "TP"]
            if len(others) != 1:
                continue
            driver, pin = others[0]
            name = f"{driver.ref} pin {pin.number}"
            if (
                c.kind(driver) == "U"
                and _MCU.search(f"{driver.value} {driver.mpn} {driver.lib_id}")
                or c.kind(driver) == "Q"
                and _switches_to_ground(c, driver, pin)
                and rail == a
            ):
                sink, confidence = name, 0.85
            else:
                continue
        yield Hit(
            title=f"{part.ref} has no series resistor between {a} and {k}",
            detail=(
                f"The LED connects {a if sink == k else rail} straight to {sink}. Nothing sets its "
                "current, so the LED or the driving pin is overloaded."
            ),
            locations=where,
            evidence=[c.cite_net(n) for n in (a, k)],
            confidence=confidence,
            fix=None if c.shorted_resistors(a, k) else _series_resistor(c, part, pins, a, k),
        )


def _series_resistor(
    c: Circuit, led: Part, pins: tuple[Pin, Pin], high: str, low: str
) -> Fix | None:
    """Wire the LED from `high` to `low` through a resistor for about 5 mA."""
    # Behind a transistor it may be a power LED that needs far more current.
    if not c.is_rail(low) and any(c.kind(p) == "Q" for p, _ in c.on(low)):
        return None
    volts = c.volts(high)
    if not volts:
        chip = next((p for p, _ in c.chips(high)), None)
        volts = c.volts(c.supply_net(chip)) if chip else None
    if not volts:
        return None
    anode, cathode = pins
    value = values.ohms(values.standard(max(volts - 2, 0.5) / 0.005))
    net = c.new_net(f"{led.ref}_A")
    edits = [
        EditOp(op="connect", ref=led.ref, pin=anode.number, net=net),
        c.new_part("R", value, high, net),
    ]
    summary = f"Add {value} in series with {led.ref} (about 5 mA)"
    if c.net(led, cathode) != low:
        edits.append(EditOp(op="connect", ref=led.ref, pin=cathode.number, net=low))
        summary = f"Turn {led.ref} around and add {value} in series (about 5 mA)"
    return Fix(summary=summary, edits=edits)


def _switches_to_ground(c: Circuit, part: Part, drain: Pin) -> bool:
    """A MOSFET with its source hard on ground; a source resistor would make a current sink."""
    if not c.pin_tokens(part, drain) & {"D", "DRAIN"}:
        return False
    return any(
        c.pin_tokens(part, p) & {"S", "SOURCE"} and names.is_ground(c.net(part, p))
        for p in part.pins
    )
