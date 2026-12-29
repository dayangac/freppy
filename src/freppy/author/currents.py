from __future__ import annotations

import re
from collections.abc import Mapping

from ..checks.names import is_ground, supply
from ..models import Limit
from .blocks import inside
from .plan import Assumed, Plan, PlanPart

_STATED = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*-?\s*(mA|milli-?amps?|A|amps?|amperes?)\b", re.IGNORECASE
)
_LOAD = re.compile(
    r"\b(?:motors?|led ?strips?|strips?|heaters?|fans?|pumps?|solenoids?|valves?|lamps?|bulbs?|loads?|"
    r"speakers?|actuators?|peltiers?|sirens?)\b", re.IGNORECASE
)  # fmt: skip
_DRIVER = re.compile(
    r"\b(?:motor|h-?bridge|half-?bridge|stepper|relay|solenoid|(?:load|power|high-?side|low-?side) switch|"
    r"darlington|power amplifier)", re.IGNORECASE
)  # fmt: skip
_OUTPUT = re.compile(
    r"\b(?:output|load|drive|drain|continuous|motor)\b.*\bcurrent\b|\bcurrent\b.*\boutput\b",
    re.IGNORECASE,
)
_SURELY = re.compile(r"\b(?:continuous|rms|dc)\b", re.IGNORECASE)
_NOT_STEADY = re.compile(
    r"peak|pulse|surge|short|limit|trip|threshold|protect|over-?current|quiescent|standby|sink|source[ds]?\b|"
    r"leak|total|ripple|inrush|stall|i/o|\blogic\b|good", re.IGNORECASE
)  # fmt: skip
_PACKAGE = re.compile(r"\b([A-Z]{2,5})\s+[Pp]ackage")
_WATTS = re.compile(r"(\d+(?:[.,]\d+)?)\s*-?\s*(?:W|watts?)\b", re.IGNORECASE)
_VOLTS = re.compile(r"(\d+(?:[.,]\d+)?)\s*-?\s*(?:V|volts?)\b", re.IGNORECASE)
UNITS = {"a": 1.0, "ma": 1e-3}


def stated_amps(text: str) -> list[float]:
    """Every current that the text names, also as a power at a voltage, in amps."""
    amps = [
        float(n.replace(",", ".")) * (1e-3 if unit.lower().startswith("m") else 1)
        for n, unit in _STATED.findall(text)
    ]
    watts, volts = ([float(n.replace(",", ".")) for n in p.findall(text)] for p in (_WATTS, _VOLTS))
    return amps + [w / v for w in watts for v in volts if v]


def is_rail(plan: Plan, net: str) -> bool:
    """Whether the net supplies chips, by its name or by a power input that hangs on it."""
    fed = any(plan.part(r).pin_types.get(n) == "power_in" for r, n in plan.nets[net])
    return not is_ground(net) and (fed or supply(net)[0])


def _words(part: PlanPart) -> str:
    return f"{part.role} {part.value}"


def _drives(part: PlanPart, pin: str) -> bool:
    """Whether this pin is the power output of a chip or the load side of a switching transistor."""
    kind = part.ref.rstrip("0123456789")
    etype = part.pin_types.get(pin, "")
    if kind == "Q":
        return part.pin_name(pin).upper() in ("D", "C", "DRAIN", "COLLECTOR")
    if kind == "K":
        return True
    return etype == "power_out" or (
        etype in ("output", "open_collector", "open_emitter") and bool(_DRIVER.search(_words(part)))
    )


def _switches(plan: Plan, part: PlanPart, owner: dict) -> bool:
    """Whether a transistor switches a load, unlike one that shifts the level of a signal."""
    if part.ref.rstrip("0123456789") != "Q":
        return True
    ends = {
        owner.get((part.ref, n)) for n in part.numbers
        if part.pin_name(n).upper() in ("S", "E", "SOURCE", "EMITTER")
    }  # fmt: skip
    return any(net and (is_ground(net) or supply(net)[0]) for net in ends)


def load_nets(plan: Plan) -> dict[str, list[tuple[str, str]]]:
    """Nets that surely carry a load, with the driving pins if they are outputs."""
    from .ampacity import heavy_pins

    owner = plan.net_of()
    found: dict[str, list[tuple[str, str]]] = {}
    for net, pins in plan.nets.items():
        if is_ground(net) or len({r for r, _ in heavy_pins(plan, net)}) < 2:
            continue
        parts = [(plan.part(r), n) for r, n in pins]
        drivers = [(p.ref, n) for p, n in parts if _drives(p, n) and _switches(plan, p, owner)]
        out = any(p.ref[0] in "JPMK" for p, _ in parts)
        feeds = any(
            p.ref[0] == "J" and len(p.numbers) == 2 and _LOAD.search(_words(p)) for p, _ in parts
        )
        if is_rail(plan, net):
            found[net] = []
        elif (drivers and out) or feeds:
            found[net] = drivers
    return found


def _steady(limit: Limit) -> float | None:
    """The amps of a cited continuous output current, or None for any other figure."""
    unit = UNITS.get(limit.unit.strip().lower())
    words = limit.parameter
    if not unit or limit.kind == "absolute" or not limit.cite or not limit.cite.page:
        return None
    if not _OUTPUT.search(words) or _NOT_STEADY.search(words):
        return None
    if _NOT_STEADY.search(limit.cite.quote) and not _SURELY.search(f"{words} {limit.cite.quote}"):
        return None
    value = next((v for v in (limit.max, limit.typ, limit.min) if v), None)
    return value * unit if value and value > 0 else None


def rated(plan: Plan, pins: list[tuple[str, str]]) -> Assumed | None:
    """The highest continuous output current that the datasheet of the driving chip gives."""
    best = None
    for ref, pin in pins:
        facts = plan.facts.get(ref)
        for limit in facts.limits if facts else ():
            amps = _steady(limit)
            if amps is None or (limit.pin and limit.pin != pin):
                continue
            if best is None or amps > best.amps:
                best = Assumed(
                    amps=round(amps, 4), ref=ref, page=limit.cite.page, quote=limit.cite.quote[:200]
                )
    return best


def read_amps(pages: Mapping[int, str], name: str) -> tuple[float, int, str] | None:
    """The highest continuous output current in the text of a datasheet, with its page and line."""
    best = None
    for number, page in sorted(pages.items()):
        for line in page.splitlines():
            if not _OUTPUT.search(line) or not _SURELY.search(line) or _NOT_STEADY.search(line):
                continue
            # A line for another package, or an entry of the revision history.
            others = [p for p in _PACKAGE.findall(line) if p not in name.upper()]
            if others or re.search(r"\.{4}|corrected|parallel", line, re.IGNORECASE):
                continue
            amps = max(stated_amps(line), default=0)
            if amps > (best[0] if best else 0):
                best = amps, number, line.strip()[:200]
    return best


def _drops(plan: Plan, text: str) -> dict[str, list[tuple[str, str]]]:
    """Outputs to a load whose current the text does not state, with the pins that drive them."""
    stated, held = stated_amps(text), inside(plan.blocks)
    return {
        net: pins for net, pins in load_nets(plan).items()
        if not is_rail(plan, net) and not any(r in held for r, _ in plan.nets[net])
        and not any(abs(plan.currents.get(net, -1) - s) < 0.02 * s for s in stated)
    }  # fmt: skip


def unstated_drivers(plan: Plan, text: str) -> list[str]:
    return sorted({r for pins in _drops(plan, text).values() for r, _ in pins})


def settle_currents(
    plan: Plan, text: str, sheets: Mapping[str, Mapping[int, str]] | None = None
) -> Plan:
    """Keep the current of an output only if the text states it, else take it from the datasheet."""
    amps, assumed, loose = dict(plan.currents), {}, set()
    for net, pins in _drops(plan, text).items():
        amps.pop(net, None)
        loose |= {r for r, _ in pins}
        found = rated(plan, pins)
        for ref, _ in pins if not found else ():
            if read := read_amps((sheets or {}).get(ref, {}), plan.part(ref).value):
                found = Assumed(amps=read[0], ref=ref, page=read[1], quote=read[2])
        if found:
            assumed[net] = found
    unsaid = [
        net for net, pins in plan.nets.items()
        if any(r in loose and plan.part(r).pin_types.get(n) == "power_in" for r, n in pins)
        and not is_ground(net) and net in amps
    ]  # fmt: skip
    return plan.model_copy(update={"currents": amps, "assumed": assumed, "unsaid": unsaid})


def unplaced(plan: Plan, text: str) -> list[str]:
    """Outputs to a load that got no current although the text names one."""
    held = inside(plan.blocks)
    return [
        net for net in load_nets(plan)
        if stated_amps(text) and not is_rail(plan, net) and net not in plan.currents
        and not any(r in held for r, _ in plan.nets[net])
    ]  # fmt: skip
