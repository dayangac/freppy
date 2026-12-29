from __future__ import annotations

import re

from ...models import Cite, EditOp, Fix, Part, Pin
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule
from .buses import identity

_STANDBY = re.compile(r"(?P<low>N)?STB(?:Y)?_?(?P<channel>\d?)(?P<low2>_N|N|#|B)?")
# Their datasheets give the standby pin a pull towards standby. TCAN334 pulls the other way.
_OPEN_IS_STANDBY = re.compile(
    r"TCAN104[2346]|ISOW1044|TJA104[24]|MCP256[12]|MCP25625|ATA656[01]|NCV7344", re.IGNORECASE
)
_PULL = re.compile(r"pull(?:ed|s)?[\s-]*(up|down)", re.IGNORECASE)


def _standby_pins(c: Circuit, part: Part) -> list[tuple[Pin, bool]]:
    """Standby inputs of the CAN channels in use, and whether a high level means standby."""
    bus = {t: c.net(part, p) for p in part.pins for t in c.pin_tokens(part, p)}
    if not any(re.fullmatch(r"CANH_?\d?", t) for t in bus):
        return []
    found = []
    for pin in part.pins:
        name = c.pin_name(part, pin)
        match = next(filter(None, map(_STANDBY.fullmatch, names.tokens(name))), None)
        if not match:
            continue
        channel = match["channel"]
        lines = [bus.get(f"{line}{channel}") or bus.get(line) for line in ("CANH", "CANL")]
        if all(lines):
            found.append((pin, not (match["low"] or match["low2"] or "~{" in name)))
    return found


def _open_level(c: Circuit, part: Part, pin: Pin) -> tuple[bool | None, Cite | None]:
    """The level the pin takes when nothing drives it, and the datasheet line that says so."""
    fact = c.pin_fact(part, pin)
    pulls = {
        x.lower() for x in _PULL.findall(f"{fact.function} {fact.requirement}" if fact else "")
    }
    if len(pulls) == 1:
        return pulls == {"up"}, fact.cite
    return None, None


@rule("transceiver-in-standby", "CAN transceiver can never leave standby", "error")
def transceiver_in_standby(c: Circuit):
    for part in c.of_kind("U"):
        for pin, high in _standby_pins(c, part):
            net = c.net(part, pin)
            name = c.pin_name(part, pin)
            others = [p for p, q in c.on(net) if (p.ref, q.number) != (part.ref, pin.number)]
            rail, cite, fix = c.is_rail(net), None, None
            absent = sorted({p.ref for p, _ in c.on_with_dnp(net) if p.dnp}) if not rail else []
            if rail:
                if not (c.is_positive(net) if high else names.is_ground(net)):
                    continue
                how = f"It is wired to {net}"
            elif any(c.kind(p) not in {"R", "TP"} for p in others):
                continue
            elif legs := c.neighbours(net, "R") if net else []:
                if not all(c.is_positive(far) if high else names.is_ground(far) for _, far in legs):
                    continue
                how = f"{legs[0][0].ref} holds it at {legs[0][1]}"
            else:
                level, cite = _open_level(c, part, pin)
                if level is None and _OPEN_IS_STANDBY.search(identity(part)):
                    level = high
                if level is not high:
                    continue
                pull = "up" if high else "down"
                how = f"It is open, so the internal pull-{pull} holds it there"
                ground = c.ground_net(part)
                if high and ground and not absent:
                    fix = Fix(
                        summary=f"Tie {part.ref} {name} to {ground}",
                        edits=[EditOp(op="connect", ref=part.ref, pin=pin.number, net=ground)],
                    )
            note = f" {', '.join(absent)} on this net is marked DNP." if absent else ""
            yield Hit(
                title=f"{part.ref} pin {pin.number} ({name}) keeps the CAN transceiver in standby",
                detail=(
                    f"{'High' if high else 'Low'} on {name} selects standby. {how}, and nothing "
                    "else drives it. In standby the transceiver sends nothing and receives only "
                    f"wake-up patterns, so the bus stays silent. Drive {name} "
                    f"{'low' if high else 'high'} from the controller, or tie it "
                    f"{'to ground' if high else 'to the logic supply'}.{note}"
                    f"{c.mark_note((part, pin))}"
                ),
                locations=[at(part, pin, net)],
                evidence=[
                    c.cite_net(net) if net and not rail else c.cite_part(part),
                    *([cite] if cite else []),
                ],
                confidence=0.75 if absent else 0.9,
                fix=fix,
            )


# VCCD is left out: on Cypress parts it is the output of the core regulator.
_CORE_SUPPLY = re.compile(r"(?!VCCD)[AD]?V(?:DD|CC)(?:A|D|IO)?(?:_?\d)?")
_MAY_STAY_OPEN = re.compile(r"module|protection|connector", re.IGNORECASE)
_MAIN_SUPPLY = re.compile(r"VMOT|VM[AB]?\d?|P?VIN\d?|PVDD\d?|PVCC\d?|VBAT|VSYS|VS|VBB")


def _makes_its_own(c: Circuit, part: Part, found: set[str]) -> bool:
    """Motor drivers and converters often make AVDD or DVDD inside from the main supply."""
    if not all(re.match("[AD]V", t) for t in found):
        return False
    return any(
        c.net(part, p) and any(map(_MAIN_SUPPLY.fullmatch, names.tokens(p.name))) for p in part.pins
    )


# A cited datasheet row makes it an error in `required-level-floating`.
@rule("supply-marked-unused", "Supply pin is marked no-connect", "warning")
def supply_marked_unused(c: Circuit):
    """ERC accepts any pin that carries a no-connect mark, even a supply input."""
    for part in c.of_kind("U"):
        if _MAY_STAY_OPEN.search(f"{part.lib_id} {part.value} {part.footprint}"):
            continue
        for pin in part.pins:
            found, fact = names.tokens(pin.name), c.pin_fact(part, pin)
            if (
                not pin.no_connect
                or pin.etype != "power_in"
                or (fact and fact.cite)
                or not found
                or not all(_CORE_SUPPLY.fullmatch(t) for t in found)
                or len(c.on_with_dnp(c.net(part, pin))) > 1
            ):
                continue
            # Pins of one name are usually joined inside the part.
            if any(p.name == pin.name and len(c.on(c.net(part, p))) > 1 for p in part.pins):
                continue
            if _makes_its_own(c, part, found):
                continue
            yield Hit(
                title=f"{part.ref} supply pin {pin.number} ({pin.name}) is marked no-connect",
                detail=(
                    f"The symbol says {pin.name} is a supply input, but nothing powers it. ERC "
                    "stays quiet because of the no-connect mark. If the symbol is right, the part "
                    "or the block behind this pin will not work. Check the datasheet."
                ),
                locations=[at(part, pin)],
                evidence=[c.cite_part(part)],
                confidence=0.75,
            )
