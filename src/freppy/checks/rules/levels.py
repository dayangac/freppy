from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from ...models import Location, Part
from .. import names, values
from ..circuit import Circuit, Conn, at
from ..kinds import has_prefix
from ..registry import Hit, rule

_IO_SUPPLY = re.compile(
    r"V?IO|VCC_?IO|VDD_?IO|IOVDD|VL|VLOGIC|VREF[AB]?|VCC[AB]|VDD[AB12]|3V3\w*|V3V?3\w*|1V8\w*|VREG\w*"
    r"|V?CAP\w*|LDO\w*|REGOUT|REG"
)
_RELEASES = re.compile(
    r"N?(?:INT|IRQ|ALERT|ALRT|PG|PGOOD|POK|FAULT|FLT|RESET|RST|BUSY|RDY|DRDY|THERM|STAT|CHG|WAKE|OD)\d*"
    r"|SDA\d?|SCL\d?|OC\d?"
)
_OTHER_LEVELS = re.compile(
    r"usb|hdmi|sd_?card|micro_?sd|ethernet|rj45|jtag|swd|debug|prog|ftdi|uart|raspberry|arduino",
    re.IGNORECASE,
)
# Digital inputs of these accept 5 V whatever their supply.
_TOLERANT = re.compile(r"74\w*?(?:LVC|LCX|AHC|VHC|LVT)|STM32|STM8|LPC1|GD32|TXS|TXB", re.IGNORECASE)
# Their inputs may sit above the supply by design.
_WIDE_INPUT = re.compile(
    r"LM[23]39|LM[23]93|LM290[134]|LM[23]58|LM[23]24|INA\d|current.?(?:sense|monitor)|LTC29|BQ\d",
    re.IGNORECASE,
)
_MODULE = re.compile(
    r"module|breakout|devkit|dev_?board|arduino|teensy|pico|esp32|esp8266|nano", re.IGNORECASE
)
_LIMITING_OHMS = 10e3
_FILTER_FARADS = 1e-9


@dataclass(frozen=True)
class _Source:
    part: Part
    pin: Conn
    volts: float
    analog: bool


def _supply(c: Circuit, part: Part) -> float | None:
    """The one voltage a chip runs from, or its highest; None when any supply is unknown."""
    found = set()
    for pin in part.pins:
        net, name = c.net(part, pin), c.pin_name(part, pin)
        if (
            net
            and not names.is_ground(net)
            and (
                names.is_power_pin(name)
                or (pin.etype == "power_in" and not names.is_ground_pin(name))
            )
        ):
            found.add(c.volts(net))
    return max(found) if found and None not in found else None


def _text(part: Part) -> str:
    return f"{part.value} {part.mpn} {part.lib_id} {part.footprint}"


def _is_pot(part: Part) -> bool:
    named = has_prefix(part.ref, "RV") or re.search(
        r"potentiometer|trimmer", _text(part), re.IGNORECASE
    )
    return len(part.pins) == 3 and bool(named)


def _connector_source(c: Circuit, conn: Conn) -> _Source | None:
    """A cable signal whose connector carries ground and exactly one supply."""
    part = conn[0]
    if len(part.pins) > 8 or _OTHER_LEVELS.search(_text(part)):
        return None
    nets = [net for p in part.pins if (net := c.net(part, p))]
    rails = {net for net in nets if c.is_positive(net)}
    volts = {c.volts(net) for net in rails}
    if not any(map(names.is_ground, nets)) or len(volts) != 1 or None in volts:
        return None
    return _Source(part, conn, volts.pop(), True)


def _wiper_source(c: Circuit, conn: Conn) -> _Source | None:
    part, pin = conn
    if pin.number != "2" or not _is_pot(part):
        return None
    ends = [c.net(part, p) for p in part.pins if p.number != "2"]
    high = [c.volts(n) for n in ends if c.is_positive(n)]
    if sum(map(names.is_ground, ends)) != 1 or len(high) != 1 or not high[0]:
        return None
    return _Source(part, conn, high[0], True)


def _chip_source(c: Circuit, conn: Conn) -> _Source | None:
    part, pin = conn
    fact = c.pin_fact(part, pin)
    way = fact.direction if fact and fact.direction else pin.etype
    if way not in {"output", "tri_state"} or pin.etype == "open_collector":
        return None
    if re.search(r"open[- ]?(?:drain|collector)", fact.function if fact else "", re.IGNORECASE):
        return None
    if any(_RELEASES.fullmatch(t.strip("~!#")) for t in c.pin_tokens(part, pin)):
        return None
    if _MODULE.search(_text(part)) or re.search(r"^Amplifier|opamp", _text(part), re.IGNORECASE):
        return None
    if any(_IO_SUPPLY.fullmatch(t) for p in part.pins for t in c.pin_tokens(part, p)):
        return None
    supplies = {
        c.volts(net)
        for p in part.pins
        if (net := c.net(part, p)) and names.is_power_pin(c.pin_name(part, p)) and c.is_rail(net)
    } - {0.0}
    if len(supplies) != 1 or None in supplies:
        return None
    return _Source(part, conn, supplies.pop(), False)


def _sources(c: Circuit, net: str) -> list[_Source]:
    found = []
    for conn in c.on(net):
        kind = c.kind(conn[0])
        source = _wiper_source(c, conn)
        if not source and kind == "J":
            source = _connector_source(c, conn)
        if not source and kind == "U":
            source = _chip_source(c, conn)
        if source:
            found.append(source)
    return found


def _only_simple(c: Circuit, net: str) -> bool:
    """No diode, transistor or unknown part that could hold the net lower."""
    return all(c.kind(p) in {"U", "R", "C", "J", "TP"} or _is_pot(p) for p, _ in c.on(net))


def _filtered(c: Circuit, net: str) -> bool:
    caps = [
        values.capacitance(p.value) for p, far in c.neighbours(net, "C") if names.is_ground(far)
    ]
    return any(x and x >= _FILTER_FARADS for x in caps)


def _reaches(c: Circuit, conn: Conn) -> tuple[_Source, list[Part], float] | None:
    """The source behind a pin, the series resistor, and the voltage that arrives."""
    net = c.net(*conn)
    if not net or c.is_rail(net) or not _only_simple(c, net):
        return None
    legs = [(p, far, values.resistance(p.value)) for p, far in c.neighbours(net, "R")]
    if any(ohms is None or c.is_positive(far) for _, far, ohms in legs):
        return None
    down = [ohms for _, far, ohms in legs if names.is_ground(far)]
    series = [(p, far, ohms) for p, far, ohms in legs if not c.is_rail(far)]
    options = [(source, [], 0.0) for source in _sources(c, net)]
    if len(series) == 1 and series[0][2] < _LIMITING_OHMS:
        part, far, ohms = series[0]
        ends = c.neighbours(far, "R")
        if _only_simple(c, far) and len(ends) == 1:
            options += [(source, [part], ohms) for source in _sources(c, far)]
    for source, through, ohms in options:
        if source.part.ref == conn[0].ref:
            continue
        # A cable signal can also be an output of the chip; an RC filter shows it is not.
        if c.kind(source.part) == "J" and not (through and _filtered(c, net)):
            continue
        if not source.analog and _TOLERANT.search(_text(conn[0])):
            continue
        volts = source.volts
        for low in down:
            volts *= low / (low + ohms) if low + ohms else 0
        return source, through, volts
    return None


@rule("signal-above-supply", "Signal is higher than the receiving chip's supply", "warning")
def signal_above_supply(c: Circuit):
    found: dict[tuple[str, float, float], list] = defaultdict(list)
    for part in c.of_kind("U"):
        supply = None if _WIDE_INPUT.search(_text(part)) else _supply(c, part)
        for pin in part.pins if supply and supply > 0 else []:
            if pin.etype not in {"input", "bidirectional", "unspecified"}:
                continue
            if names.is_power_pin(pin.name) or names.is_ground_pin(pin.name):
                continue
            hit = _reaches(c, (part, pin))
            if hit and hit[2] > supply + 0.3:
                found[part.ref, supply, hit[0].volts].append((part, pin, *hit))
    for (ref, supply, high), rows in sorted(found.items()):
        shown = "; ".join(
            f"pin {pin.number} ({c.pin_name(part, pin)}) from {source.part.ref}"
            + (f" through {', '.join(p.ref for p in through)}" if through else "")
            for part, pin, source, through, _ in rows[:8]
        )
        places: dict[tuple, Location] = {}
        for part, pin, source, through, _ in rows:
            for x in [
                at(part, pin, c.net(part, pin)),
                at(source.part, source.pin[1], c.net(*source.pin)),
                *map(at, through),
            ]:
                places[x.ref, x.pin, x.net] = x
        nets = sorted({c.net(part, pin) for part, pin, *_ in rows})
        yield Hit(
            title=f"{ref} runs from {supply:g} V but takes signals from {high:g} V parts",
            detail=f"{shown}. Nothing divides or shifts the level. A pin above the chip's supply "
            "can be damaged or read wrongly. Ignore this if the source never swings above "
            f"{supply:g} V or the pin is rated for {high:g} V.",
            locations=list(places.values()),
            evidence=[c.cite_net(n) for n in nets[:8]],
            confidence=0.7,
        )
