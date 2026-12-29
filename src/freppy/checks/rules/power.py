from __future__ import annotations

import re
from collections import defaultdict

from ...models import EditOp, Fix, Limit, Part, PartFacts, Pin
from .. import names, values
from ..circuit import Circuit, at, extent
from ..registry import Hit, rule

_NOT_A_PIN_VOLTAGE = re.compile(
    r"\besd\b|\bhbm\b|\bcdm\b|human body|charged|different|between|ripple|dropout|threshold|logic"
    r"|hysteresis|offset|output|reference|feedback|transient|surge|pulse|\bv[io][hl]\b|programming",
    re.IGNORECASE,
)
_SUPPLY_PARAMETER = re.compile(
    r"suppl|power|operating voltage|input voltage|\bv(?:dd|cc|in|bus|s|m)\w*\b", re.IGNORECASE
)
_RELATIVE = re.compile(r"\bV(?!olt)\w{0,6}\s*\+\s*0?\.?\d")
_HAS_OWN_CAPS = re.compile(r"module|esd|tvs|usblc|tpd\d|prtr|rclamp|devkit|breakout", re.IGNORECASE)
_OPEN_DRAIN = re.compile(r"open[- ]?(?:drain|collector)", re.IGNORECASE)
_BACKUP = re.compile(r"VBAT|VBACKUP|VBCKP")
KNOWN_KINDS = {"U", "R", "FB", "L", "J", "D", "Q", "TP", "F", "JP", "SW", "BT", "X"}
# Above this, leakage and noise at the feedback pin matter.
MAX_DIVIDER = 2.2e6
# A limit between two pins says nothing about the voltage to ground.
_BETWEEN_PINS = re.compile(
    r"\b(?:to|and|respect to|relative to)\s+(?!(?:[AP]?GND|VSS|ground)\b)[A-Z]{2}|\w\s*[-–]\s*[A-Z]{2}"
)


def _applies(c: Circuit, part: Part, pin: Pin, limit: Limit) -> bool:
    name = c.pin_name(part, pin)
    if limit.pin:
        wanted = {limit.pin.strip().upper()}
        return pin.number.upper() in wanted or bool(c.pin_tokens(part, pin) & wanted)
    if limit.kind == "absolute" and pin.number in _listed_pins(c, part, limit):
        return True
    if not names.is_power_pin(name):
        return False
    words = set(re.findall(r"[A-Z][A-Z0-9_+]*", limit.parameter.upper()))
    if c.pin_tokens(part, pin) & words:
        return True
    supplies = {n for p in part.pins if names.is_power_pin(n := c.pin_name(part, p))}
    return len(supplies) == 1 and bool(re.search(r"supply voltage", limit.parameter, re.IGNORECASE))


def _listed_pins(c: Circuit, part: Part, limit: Limit) -> set[str]:
    """Numbers of the pins a row such as "Pin voltage FB, PG, VOS" names, if all are real pins."""
    if _BETWEEN_PINS.search(limit.parameter):
        return set()
    found = set()
    for word in re.findall(r"\b[A-Z][A-Z0-9_+]*(?![\w+])", limit.parameter):
        numbers = {p.number for p in part.pins if word in names.tokens(c.pin_name(part, p))}
        if not numbers:
            return set()
        found |= numbers
    return found


def _limits(c: Circuit, part: Part, pin: Pin, kind: str) -> list[tuple[Limit, float, float]]:
    found = []
    for limit in c.facts[part.ref].limits:
        if limit.kind != kind or _NOT_A_PIN_VOLTAGE.search(limit.parameter):
            continue
        # "VDD + 0.3" is often extracted as a bare 0.3.
        if limit.cite and _RELATIVE.search(limit.cite.quote):
            continue
        low, high = (values.in_unit(v, limit.unit, "V") for v in (limit.min, limit.max))
        if high is not None and high < 1:
            continue
        if (low is None and high is None) or not _applies(c, part, pin, limit):
            continue
        found.append((limit, low if low is not None else -1e9, high if high is not None else 1e9))
    return found


@rule("supply-voltage-limit", "Rail voltage outside a pin's datasheet limits", "error", ["facts"])
def supply_voltage_limit(c: Circuit):
    for part in c.parts:
        if part.ref not in c.facts:
            continue
        seen: dict[tuple[str, str], Hit] = {}
        for pin in part.pins:
            net = c.net(part, pin)
            volts = c.volts(net)
            if net is None:
                continue
            if hit := _pulled_too_high(c, part, pin):
                seen[net, "pull-up"] = hit
            if not volts:
                continue
            named = names.supply(net)[1] is not None
            for kind in ("absolute", "recommended"):
                limits = _limits(c, part, pin, kind)
                if kind == "recommended":
                    limits = [x for x in limits if _SUPPLY_PARAMETER.search(x[0].parameter)]
                    limits = [x for x in limits if names.is_power_pin(c.pin_name(part, pin))]
                if not limits:
                    continue
                # Several rows for one pin are usually variants or conditions; use the widest.
                top = max(limits, key=lambda x: x[2])
                low = min(limits, key=lambda x: x[1])
                if volts > top[2] * 1.001:
                    limit, bound, side = top[0], top[2], "above"
                elif volts < low[1] * (0.999 if low[1] > 0 else 1.001):
                    if kind == "absolute" and volts > 0:
                        continue
                    limit, bound, side = low[0], low[1], "below"
                else:
                    continue
                name = c.pin_name(part, pin) or pin.number
                word = "absolute maximum" if kind == "absolute" else "recommended range"
                effect = (
                    "This can destroy the part at power-up."
                    if kind == "absolute"
                    else "The part is not guaranteed to work at this voltage."
                )
                seen.setdefault(
                    (net, name),
                    Hit(
                        title=f"{part.ref} {name} is on {net} ({volts:g} V), {side} its {word}",
                        detail=f"{limit.parameter}: limit {bound:g} V for {c.facts[part.ref].mpn}, "
                        f"but the rail is {volts:g} V. {effect}",
                        locations=[at(part, pin, net)],
                        evidence=[c.cite_net(net), *([limit.cite] if limit.cite else [])],
                        confidence=0.95 if named else 0.85,
                        severity="error" if kind == "absolute" else "warning",
                    ),
                )
                break
        yield from seen.values()


def _pulled_too_high(c: Circuit, part: Part, pin: Pin) -> Hit | None:
    """An open-drain output rises to its pull-up rail whenever it is released."""
    net, fact = c.net(part, pin), c.pin_fact(part, pin)
    released = pin.etype == "open_collector" or (
        fact
        and fact.direction == "output"
        and _OPEN_DRAIN.search(f"{fact.function} {fact.requirement}")
    )
    if not released or c.is_rail(net):
        return None
    # Diodes and transistors can clamp the net below the rail.
    if any(c.kind(p) not in {"U", "R", "C", "J", "TP"} for p, _ in c.on(net)):
        return None
    pulls = [(p, far, c.volts(far)) for p, far in c.neighbours(net, "R")]
    limits = _limits(c, part, pin, "absolute")
    if not pulls or not limits or any(v is None for _, _, v in pulls):
        return None
    limit, _, bound = max(limits, key=lambda x: x[2])
    if min(v for _, _, v in pulls) <= bound * 1.001:
        return None
    resistor, rail, volts = max(pulls, key=lambda x: x[2])
    name = c.pin_name(part, pin) or pin.number
    return Hit(
        title=f"{part.ref} {name} is pulled up to {rail} ({volts:g} V) by {resistor.ref}, above "
        "its absolute maximum",
        detail=f"{limit.parameter}: limit {bound:g} V for {c.facts[part.ref].mpn}. {name} is an "
        f"open-drain output, so it rises to {volts:g} V when it is released. This can destroy the "
        "part. Pull it up to a rail within the limit.",
        locations=[at(part, pin, net), at(resistor), at(resistor, None, rail)],
        evidence=[c.cite_net(net), *([limit.cite] if limit.cite else [])],
        confidence=0.85,
    )


def _supply_pins(c: Circuit) -> dict[tuple[str, str], list[Pin]]:
    """Supply input pins of chips that need a capacitor, grouped by part and net."""
    found: dict[tuple[str, str], list[Pin]] = defaultdict(list)
    for part in c.of_kind("U"):
        if len(part.pins) < 3 or _HAS_OWN_CAPS.search(
            f"{part.lib_id} {part.value} {part.footprint}"
        ):
            continue
        for pin in part.pins:
            net, name = c.net(part, pin), c.pin_name(part, pin)
            if (
                net
                and not names.is_ground(net)
                and names.is_power_pin(name)
                and pin.etype in {"power_in", "unspecified"}
                and not _BACKUP.search(name.upper())
            ):
                found[part.ref, net].append(pin)
    return found


def decouplers(c: Circuit, net: str) -> list[tuple[Part, str]]:
    """Two-pin parts from the net, or from beyond a small series part, to another rail."""
    return [
        (part, near)
        for near in sorted(c.joined(net, 10))
        for part, far in c.neighbours(near, "C", "?")
        if c.is_rail(far) or c.kind(part) == "C"
    ]


@rule("decoupling-missing", "Supply pin has no decoupling capacitor", "warning")
def decoupling_missing(c: Circuit):
    by_net: dict[str, list[tuple[Part, Pin]]] = defaultdict(list)
    for (ref, net), pins in _supply_pins(c).items():
        by_net[net] += [(c.design.part(ref), pin) for pin in pins]
    for net, conns in sorted(by_net.items()):
        if decouplers(c, net) or any(c.kind(p) not in KNOWN_KINDS for p, _ in c.on(net)):
            continue
        absent = sorted({p.ref for p, _ in c.on_with_dnp(net) if p.dnp and c.kind(p) == "C"})
        note = f" {', '.join(absent)} would do it but is marked DNP." if absent else ""
        note += c.mark_note(*conns)
        users = ", ".join(sorted({p.ref for p, _ in conns}))
        yield Hit(
            title=f"No decoupling capacitor on {net}, which supplies {users}",
            detail=(
                f"No fitted capacitor connects to {net}. Switching current then comes through the "
                f"full supply path, which causes resets and noise.{note}"
            ),
            locations=[at(part, pin, net) for part, pin in conns],
            evidence=[c.cite_net(net)],
            confidence=0.85 if c.is_positive(net) else 0.7,
            fix=None if absent else _decoupling_fix(c, net, [p for p, _ in conns]),
        )


def _decoupling_fix(c: Circuit, net: str, parts: list[Part]) -> Fix | None:
    unique = {p.ref: p for p in parts}
    grounds = {ref: c.ground_net(p) for ref, p in unique.items()}
    if None in grounds.values():
        return None
    return Fix(
        summary=f"Add 100nF from {net} to ground at {', '.join(sorted(unique))}",
        edits=[c.new_part("C", "100nF", net, grounds[ref]) for ref in sorted(unique)],
    )


_FAR_MM = 10.0


@rule("decoupling-far", "Nearest decoupling capacitor is far away", "warning", ["board"])
def decoupling_far(c: Circuit):
    for (ref, net), pins in _supply_pins(c).items():
        part = c.design.part(ref)
        targets = [pad for pin in pins for pad in c.pads_of(part, pin.number)]
        capacitors = [(p, near) for p, near in decouplers(c, net) if c.kind(p) == "C"]
        gaps = [
            (c.distance(target, pad), cap.ref)
            for cap, near in capacitors
            for pin in cap.pins
            if c.net(cap, pin) == near
            for pad in c.pads_of(cap, pin.number)
            for target in targets
        ]
        # A capacitor without pads is not placed yet, so its distance is unknown.
        if not gaps or any(p.ref not in c.pads for p, _ in capacitors):
            continue
        gap, nearest = min(gaps)
        if gap <= _FAR_MM:
            continue
        yield Hit(
            title=f"{ref} nearest decoupling capacitor on {net} is {gap:.0f} mm away",
            detail=(
                f"{nearest} is the closest capacitor to {ref} "
                f"{c.pin_name(part, pins[0])} at {gap:.1f} mm. Track inductance over that distance "
                "defeats a decoupling capacitor; place one within a few millimetres."
            ),
            locations=[
                *(at(part, pin, net) for pin in pins),
                at(c.design.part(nearest)),
            ],
            evidence=[c.cite_net(net)],
            confidence=0.75,
        )


def reference(facts: PartFacts) -> tuple[float, Limit] | None:
    """The feedback reference voltage, when the sheet gives one value."""
    refs = [
        (value, limit)
        for limit in facts.limits
        if re.search(r"feedback|reference|\bV_?(?:FB|REF|ADJ)\b", limit.parameter, re.IGNORECASE)
        and re.search(r"volt|\bV_?(?:FB|REF|ADJ)\b", limit.parameter, re.IGNORECASE)
        and not re.search(r"line|load|regulation|accura|toler", limit.parameter, re.IGNORECASE)
        and (value := values.in_unit(_middle(limit), limit.unit, "V"))
    ]
    if not refs or max(v for v, _ in refs) > 1.02 * min(v for v, _ in refs):
        return None
    return refs[0]


@rule("feedback-divider", "Feedback divider sets the wrong voltage", "error", ["facts"])
def feedback_divider(c: Circuit):
    for part in c.of_kind("U", "Q"):
        facts = c.facts.get(part.ref)
        if not facts:
            continue
        known = reference(facts)
        if not known:
            continue
        volts, limit = known
        for pin in part.pins:
            if not c.pin_tokens(part, pin) & {"FB", "VFB", "ADJ", "FEEDBACK", "VSENSE"}:
                continue
            net = c.net(part, pin)
            legs = c.neighbours(net, "R") if net else []
            low = [p for p, far in legs if names.is_ground(far)]
            high = [(p, far) for p, far in legs if not names.is_ground(far)]
            if len(low) != 1 or len(high) != 1 or c.volts(high[0][1]) is None:
                continue
            if any(c.kind(p) not in {"R", "C", "TP"} for p, _ in c.on(net) if p.ref != part.ref):
                continue
            (top, rail), bottom = high[0], low[0]
            r_top, r_bottom = values.resistance(top.value), values.resistance(bottom.value)
            if not r_top or not r_bottom:
                continue
            grounded = any(names.is_ground(c.net(part, p)) for p in part.pins)
            # Three-terminal parts (LM317) hold the reference between OUT and ADJ, not to ground.
            ratio = r_top / r_bottom if grounded else r_bottom / r_top
            actual, wanted = volts * (1 + ratio), c.volts(rail)
            error = abs(actual - wanted) / wanted
            if wanted <= 0 or error <= 0.06:
                continue
            yield Hit(
                title=f"{part.ref} divider sets {rail} to {actual:.2f} V, not {wanted:g} V",
                detail=(
                    f"{top.ref} = {top.value} and {bottom.ref} = {bottom.value} with a "
                    f"{volts:g} V reference give {actual:.2f} V. The net name promises "
                    f"{wanted:g} V, so every part on {rail} gets the wrong supply."
                ),
                locations=[at(part, pin, net), at(top), at(bottom), at(top, None, rail)],
                evidence=[c.cite_net(net), *([limit.cite] if limit.cite else [])],
                confidence=0.9,
                severity="error" if error > 0.12 else "warning",
                fix=_divider_fix(top, bottom, (r_top, r_bottom), wanted / volts - 1, grounded),
            )


def _divider_fix(
    top: Part, bottom: Part, ohms: tuple[float, float], ratio: float, grounded: bool
) -> Fix | None:
    """Keep the resistor beside the reference, which sets the divider current; change the other."""
    if ratio <= 0:
        return None
    swapped = ohms[1] / ohms[0] if grounded else ohms[0] / ohms[1]
    if abs(swapped - ratio) <= 0.03 * ratio:
        return Fix(
            summary=f"Swap the values of {top.ref} and {bottom.ref}",
            edits=[
                EditOp(op="set_value", ref=top.ref, value=bottom.value),
                EditOp(op="set_value", ref=bottom.ref, value=top.value),
            ],
        )
    part, base = (top, ohms[1]) if grounded else (bottom, ohms[0])
    if base * ratio > MAX_DIVIDER:
        return None
    value = values.ohms(values.standard(base * ratio, precise=True))
    return Fix(
        summary=f"Change {part.ref} from {part.value} to {value}",
        edits=[EditOp(op="set_value", ref=part.ref, value=value)],
    )


def _middle(limit: Limit) -> float | None:
    if limit.typ is not None:
        return limit.typ
    if limit.min is not None and limit.max is not None:
        return (limit.min + limit.max) / 2
    return None


_DRAWS = re.compile(r"(?:supply|input|operating) current", re.IGNORECASE)
_NEEDS = re.compile(r"current\b.*\b(?:delivered|provided|supplied)\b.*\bsupply", re.IGNORECASE)


def _ampacity(width_mm: float, copper_mm: float, outer: bool, rise: float) -> float:
    area = width_mm * copper_mm / 0.0254**2
    return (0.048 if outer else 0.024) * rise**0.44 * area**0.725


@rule("track-too-thin", "Track cannot carry a known current", "warning", ["board"])
def track_too_thin(c: Circuit):
    known: dict[str, tuple[float, Part, Pin, str, list]] = {}
    for part in c.of_kind("F"):
        match = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(m?)A\b", part.value)
        for pin in part.pins if match else []:
            amps = float(match[1]) * (1e-3 if match[2] else 1)
            if net := c.net(part, pin):
                source = f"fuse {part.ref} lets {amps:g} A through"
                known[net] = (amps, part, pin, source, [c.cite_part(part)])
    for part in c.of_kind("U"):
        for limit in c.facts[part.ref].limits if part.ref in c.facts else []:
            if not limit.pin:
                continue
            if limit.kind == "typical" and _DRAWS.search(limit.parameter):
                amps, verb = values.in_unit(limit.typ or limit.max, limit.unit, "A"), "draws"
            elif limit.kind == "recommended" and _NEEDS.search(limit.parameter):
                amps = values.in_unit(limit.min, limit.unit, "A")
                verb = "needs a supply of at least"
            else:
                continue
            for pin in part.pins:
                net = c.net(part, pin)
                if not amps or not net or not _applies(c, part, pin, limit):
                    continue
                if amps > known.get(net, (0,))[0]:
                    source = f"{part.ref} {verb} {amps:g} A"
                    known[net] = (amps, part, pin, source, [limit.cite] if limit.cite else [])

    board = c.design.board
    for net, (amps, part, pin, source, cites) in sorted(known.items()):
        tracks = [t for t in board.tracks if t.net == net]
        if names.is_ground(net) or not tracks or any(z.net == net for z in board.zones):
            continue
        outer = {"F.Cu", "B.Cu", "top", "bottom"}
        # 40 C rise is already hot, so this only fires on tracks that are clearly too thin.
        best = max(_ampacity(t.width, 0.035, t.layer in outer, 40) for t in tracks)
        at_pad = 0.0
        for pad in c.pads_of(part, pin.number):
            points, _ = extent(pad)
            half = max(pad.width, pad.height) / 2
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            left, right = min(pad.x - half, *xs), max(pad.x + half, *xs)
            top, bottom = min(pad.y - half, *ys), max(pad.y + half, *ys)
            for t in tracks:
                ends = ((t.x1, t.y1), (t.x2, t.y2))
                if any(left <= x <= right and top <= y <= bottom for x, y in ends):
                    at_pad += _ampacity(t.width, 0.035, t.layer in outer, 40)
        if max(best, at_pad) >= amps:
            continue
        widest = max(t.width for t in tracks)
        yield Hit(
            title=f"{net} tracks are too thin for {amps:g} A",
            detail=(
                f"The widest track on {net} is {widest:g} mm, good for about {best:.1f} A at a "
                f"40 C rise (IPC-2221, 35 um copper), but {source}. The track can overheat "
                "or lift."
            ),
            locations=[at(part, pin, net)],
            evidence=[c.cite_net(net), *cites],
            confidence=0.8,
        )
