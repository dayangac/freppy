from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from ...models import Cite, EditOp, Fix, Part, Pin
from .. import names
from ..circuit import Circuit, at
from ..control import Kind, Level, control_kind
from ..registry import Hit, rule
from .buses import _i2c_line, identity

_OTHER: dict[Level, Level] = {"high": "low", "low": "high"}
_SWITCHES_ON = {"enable", "output_enable", "chip_select"}
_STATE = {
    "enable": "switched off", "output_enable": "with its outputs off", "shutdown": "in shutdown",
    "reset": "in reset", "standby": "in standby", "chip_select": "deselected",
}  # fmt: skip
# EN_DITHER or LDO_EN switches one feature, not the part.
_WHOLE_PART = re.compile(r"EN(?:ABLE)?_?(?:\d|[A-D]|N)?|ENA|N_?EN|CE_?N?|N_?CE|ON", re.IGNORECASE)
_BAR_BY_CUSTOM = re.compile(r"(OE|CS|RST|RESET|SHDN|STBY|SLEEP|PD|PWDN)_?B", re.IGNORECASE)
# These buffers switch on with a high level, and symbols often copy the bar from the 125.
_HIGH_IS_ON = re.compile(r"74[A-Z]*(?:\dG)?(?:126|241)", re.IGNORECASE)
_PORT = re.compile(r"P[A-Z]?\d+(?:\.\d+)?|(?:GP)?IO_?\d+", re.IGNORECASE)
_OUTPUT = re.compile(r"V?OUT\w*|\w*OUT|VO\d?|SW\d?|LX\d?|Q[A-H]?\d?|\d?Y\d?|CLK_?\d", re.IGNORECASE)
_LEVEL = re.compile(
    r"\b(?P<low>low|logic 0|[ap]?gnd|ground)\b|\b(?P<high>high|logic 1|v(?:in|cc|dd|io)\w?)\b",
    re.IGNORECASE,
)
_EFFECT = re.compile(
    r"\b(?P<off>disabl\w+|shut\w*[- ]?down|turn(?:s|ed)?[- ]off|power(?:s|ed)?[- ]?down|reset\w*"
    r"|stand-?by|sleep|hi-?z)\b"
    r"|\b(?P<on>enabl\w+|turn(?:s|ed)?[- ]on|(?:normal )?operation|selects?|selected)\b",
    re.IGNORECASE,
)
_UNSURE = re.compile(
    r"\bnot\b|\bn't\b|\bunless\b|\bfloat|\bopen\b|\bunused\b|\bedge\b", re.IGNORECASE
)
_DATA_OUT = {"MISO", "SDO", "SO", "DO", "CIPO", "DOUT"}
_DATA_IN = {"MOSI", "SDI", "SI", "DI", "COPI", "DIN"}


@dataclass(frozen=True)
class _Control:
    pin: Pin
    kind: Kind
    off: Level
    # "datasheet", "name", or "custom" for a trailing B that only usage makes a bar.
    source: str
    cite: Cite | None = None


def _off_level(text: str) -> Level | None:
    """The level that a datasheet text says switches the part off, if all of it agrees."""
    votes: set[Level] = set()
    text = re.sub(r"high[- ]impedance|high[- ]z\b", "hi-z", text, flags=re.IGNORECASE)
    for sentence in re.split(r"(?<=[.;])\s+", text):
        if _UNSURE.search(sentence):
            continue
        levels = [m.lastgroup for m in _LEVEL.finditer(sentence)]
        effects = [m.lastgroup for m in _EFFECT.finditer(sentence)]
        if not levels or len(levels) != len(effects):
            continue
        votes |= {x if e == "off" else _OTHER[x] for x, e in zip(levels, effects, strict=True)}
    return votes.pop() if len(votes) == 1 else None


def _control(c: Circuit, part: Part, pin: Pin) -> _Control | None:
    fact = c.pin_fact(part, pin)
    name = fact.name if fact and fact.cite and control_kind(fact.name) else pin.name
    found = control_kind(name)
    if not found or found[0] in {"mode", "boot"}:
        return None
    kind, active = found
    plain = re.sub(r"[~{}#*]", "", name).strip("/")
    if kind == "enable" and not _WHOLE_PART.fullmatch(plain.split("/")[0]):
        return None
    # A port pin only has this function if the firmware leaves it so.
    if any(_PORT.fullmatch(t) for t in names.tokens(name)):
        return None
    if fact and fact.cite and (off := _off_level(f"{fact.function}. {fact.requirement}")):
        return _Control(pin, kind, off, "datasheet", fact.cite)
    if kind == "output_enable" and _HIGH_IS_ON.search(identity(part)):
        return None
    source = "name"
    if active is None:
        stem = _BAR_BY_CUSTOM.fullmatch(plain)
        # Beside an OEA pin, OEB is the second channel.
        if not stem or any(f"{stem[1]}A".upper() in c.pin_tokens(part, p) for p in part.pins):
            return None
        active, source = "low", "custom"
    return _Control(pin, kind, _OTHER[active] if kind in _SWITCHES_ON else active, source)


def _tied(c: Circuit, part: Part, pin: Pin) -> tuple[Level, str, Part | None] | None:
    """The level a pin is held at for good, the rail, and the resistor in between."""
    net, through = c.net(part, pin), None
    if net and not c.is_rail(net):
        others = [p for p, q in c.on(net) if (p.ref, q.number) != (part.ref, pin.number)]
        legs = c.neighbours(net, "R")
        if len(legs) != 1 or any(c.kind(p) not in {"R", "C", "TP"} for p in others):
            return None
        through, net = legs[0]
    if names.is_ground(net):
        return "low", net, through
    return ("high", net, through) if net and c.is_positive(net) else None


def _used(c: Circuit, part: Part, pin: Pin) -> bool:
    net = c.net(part, pin)
    return bool(net) and any(p.ref != part.ref for p, _ in c.on(net))


def _channel(name: str) -> str:
    return re.sub(r"\D", "", name)


def _still_wanted(c: Circuit, part: Part, held: _Control, same_kind: list[_Control]) -> bool:
    """Whether something is wired to what this pin switches off."""
    if held.kind == "chip_select":
        return _on_spi(c, part)
    outputs = [
        p
        for p in part.pins
        if c.direction(part, p) == "output"
        or p.etype in {"power_out", "tri_state", "open_collector"}
        or any(_OUTPUT.fullmatch(t) for t in c.pin_tokens(part, p))
    ]
    number = _channel(held.pin.name)
    mine = [p for p in outputs if number and _channel(p.name)[:1] == number]
    if not mine and len(same_kind) > 1:
        # Which outputs belong to which pin is unknown, so all of them must be off.
        tied = [_tied(c, part, x.pin) for x in same_kind]
        if any(not t or t[0] != x.off for t, x in zip(tied, same_kind, strict=True)):
            return False
    signals = [
        p
        for p in part.pins
        if p is not held.pin and not c.is_rail(c.net(part, p)) and not control_kind(p.name)
    ]
    return any(_used(c, part, p) for p in mine or outputs or signals)


def _on_spi(c: Circuit, part: Part) -> bool:
    """Many sensors speak I2C while chip select is high; then the data output is a strap."""
    ends = []
    for wanted in (_DATA_IN, _DATA_OUT):
        nets = [
            net
            for p in part.pins
            if c.pin_tokens(part, p) & wanted and _used(c, part, p)
            if (net := c.net(part, p)) and not c.is_rail(net)
        ]
        ends.append([n for n in nets if not _i2c_line(names.leaf(n)) and not c.neighbours(n, "R")])
    return all(ends)


@rule("control-pin-inactive", "Control pin holds the part switched off", "error")
def control_pin_inactive(c: Circuit):
    for part in c.of_kind("U"):
        # The CAN rule covers their standby pins.
        if any(t.startswith("CANH") for p in part.pins for t in c.pin_tokens(part, p)):
            continue
        if any(names.supply(n := c.net(part, p))[0] and not c.is_positive(n) for p in part.pins):
            continue
        yield from _held_off(c, part)


def _held_off(c: Circuit, part: Part) -> Iterator[Hit]:
    controls = [x for p in part.pins if (x := _control(c, part, p))]
    for held in controls:
        pin, tied = held.pin, _tied(c, part, held.pin)
        if pin.etype in {"output", "power_out", "power_in"} or not tied or tied[0] != held.off:
            continue
        if not _still_wanted(c, part, held, [x for x in controls if x.kind == held.kind]):
            continue
        level, rail, through = tied
        name, net = c.pin_name(part, pin), c.net(part, pin)
        absent = sorted({p.ref for p, _ in c.on_with_dnp(net) if p.dnp}) if through else []
        how = f"{through.ref} holds it at {rail}" if through else f"It is wired to {rail}"
        ground = c.ground_net(part)
        fix = None
        if level == "high" and not through and ground:
            fix = Fix(
                summary=f"Tie {part.ref} {name} to {ground}",
                edits=[EditOp(op="connect", ref=part.ref, pin=pin.number, net=ground)],
            )
        doubt = (
            ""
            if held.source == "datasheet"
            else f" That a {level} level does this comes from the pin name alone, so check the "
            "datasheet."
        )
        sure = held.source == "datasheet" or (held.source == "name" and not through)
        yield Hit(
            title=f"{part.ref} pin {pin.number} ({name}) keeps the part {_STATE[held.kind]}",
            detail=f"{how}, and nothing else drives it, so {part.ref} stays {_STATE[held.kind]} for "
            f"good although other parts are wired to it.{doubt}"
            + (f" {', '.join(absent)} on this net is marked DNP." if absent else ""),
            locations=[at(part, pin, net), *([at(through)] if through else [])],
            evidence=[c.cite_part(part), *([held.cite] if held.cite else [])],
            confidence=0.9 if held.source == "datasheet" else 0.8 if sure else 0.65,
            severity="error" if sure and not absent and not c.partly_note(part) else "warning",
            fix=fix,
        )
