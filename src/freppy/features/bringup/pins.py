from __future__ import annotations

import re

from ...checks import names
from ...checks.circuit import Circuit
from ...checks.control import control_kind
from ...models import Cite, Part, Pin
from .model import Controller, Direction, LeftOut, PinRow
from .signals import DEBUG, role_of

_PORT = re.compile(r"P([A-K])(\d{1,2})")
_NRF = re.compile(r"P(\d)\.(\d{1,2})")
_GPIO = re.compile(r"(?:GPIO|GP|IO)_?(\d{1,2})")
_NAMED = re.compile(r"[DA]\d{1,2}")
# PC14-OSC32_IN and GPIO26_ADC0: the pin first, then what else it can do.
_FIRST = re.compile(r"(P[A-K]\d{1,2}|P\d\.\d{1,2}|(?:GPIO|GP|IO)_?\d{1,2}|[DA]\d{1,2})[_\-].+")
_LATER = re.compile(r".+_(GPIO\d{1,2})")
_FAMILIES = [
    ("xiao", r"XIAO"),
    ("esp32", r"ESP32|ESP-?WROOM-32|ESP-?WROVER"),
    ("rp2040", r"RP2040|RP2350|PICO\b|RASPBERRYPI_PICO"),
    ("stm32", r"STM32"),
    ("avr328", r"ATMEGA(?:48|88|168|328)P?B?(?![0-9])"),
    ("arduino", r"ARDUINO"),
    ("nrf", r"NRF5[1-4]"),
    (
        "other",
        r"ATMEGA|ATTINY|ATSAM|SAMD\d|GD32|CH32|PIC\d{2}|DSPIC|MSP430|MSPM0|LPC\d|EFM\d|EFR32|KINETIS|MK\d{2}|ESP8266|ESP-?12|TEENSY|NUCLEO|CY8C|R7FA",
    ),
]
# Chips with numbered pins that run no firmware of the user.
_NOT_ONE = re.compile(
    r"^Interface|CP210|FT[24]\d\d|MCP230|PCF857|PCA9[5-7]|TCA[69]|74HC|TLC59|SX150|EXPANDER",
    re.IGNORECASE,
)
_STRAP = re.compile(
    r"strap|boot[- ]?(?:mode|select|option|config)|(?:sampled|latched)[^.]{0,40}(?:reset|power)|selects? [^.]{0,30}boot",
    re.IGNORECASE,
)
_FLASH = re.compile(
    r"(?:connect|used|reserved|dedicated|internal|integrated|embedded|in-package)[^.]{0,60}\bflash\b"
    r"|\bflash\b[^.]{0,60}(?:not recommended|should not|must not|cannot|unavailable)",
    re.IGNORECASE,
)
_INPUT_ONLY = re.compile(
    r"input[- ]only|only (?:be )?(?:used )?(?:as )?(?:an )?inputs?\b|\bno output\b", re.IGNORECASE
)


def codes_of(name: str) -> list[str]:
    """How the maker of the chip calls the pin, if it is one that firmware can drive."""
    found = []
    for token in re.split(r"[/\s,()|]+", name.upper()):
        if m := _FIRST.fullmatch(token) or _LATER.fullmatch(token):
            token = m[1]
        if m := _PORT.fullmatch(token):
            found.append(f"P{m[1]}{int(m[2])}")
        if m := _NRF.fullmatch(token):
            found.append(f"P{m[1]}.{int(m[2]):02d}")
        if m := _GPIO.fullmatch(token):
            found.append(f"GPIO{int(m[1])}")
        if _NAMED.fullmatch(token):
            found.append(token)
    return list(dict.fromkeys(found))


def code_of(name: str) -> str | None:
    return next(iter(codes_of(name)), None)


def _also(name: str, code: str | None) -> list[str]:
    """Further ports, not other names of the same one such as GPIO2/A0/D0."""
    return [x for x in codes_of(name)[1:] if code and code[0] == "P" and x[0] == "P"]


def family_of(c: Circuit, part: Part) -> str | None:
    if c.kind(part) != "U" or part.dnp:
        return None
    text = f"{part.mpn or ''} {part.value} {(part.lib_id or '').rpartition(':')[2]}".upper()
    known = next((f for f, pattern in _FAMILIES if re.search(pattern, text)), None)
    count = len({x for p in part.pins if (x := code_of(p.name))})
    if known:
        return known if count >= 3 else None
    if _NOT_ONE.search(part.lib_id or "") or _NOT_ONE.search(text):
        return None
    return (
        "other"
        if count >= 8 and any(not _NAMED.fullmatch(code_of(p.name) or "D0") for p in part.pins)
        else None
    )


def clean(text: str) -> str:
    """A name that every language here accepts, in capitals."""
    text = re.sub(r"~\{([^}]*)\}", r"\1_N", text.replace("{slash}", "_"))
    text = re.sub(r"\+$", "_P", re.sub(r"(?<=[A-Za-z0-9])-$", "_N", text))
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()[:40].strip("_")
    return f"N{text}" if text[:1].isdigit() else text


def _label(c: Circuit, part: Part, pin: Pin, net: str) -> str:
    if not names.is_auto(net):
        return clean(names.leaf(net))
    for _, far in c.neighbours(net, "R"):
        if not names.is_auto(far) and not c.is_rail(far):
            return clean(names.leaf(far))
    others = [(p, q) for p, q in c.on(net) if p.ref != part.ref]
    others.sort(key=lambda x: (c.kind(x[0]) in {"R", "C"}, x[0].ref))
    if others:
        other, there = others[0]
        name = there.name.strip("~")
        return clean(
            f"{other.ref}_{name}"
            if name and not name.startswith("Pin_")
            else f"{other.ref}_{there.number}"
        )
    return clean(pin.name)


def hangs(c: Circuit, part: Part, net: str) -> list[str]:
    """What is on the pin, seen through one resistor."""
    found = []
    for other, pin in c.on(net):
        if other.ref == part.ref:
            continue
        if c.kind(other) == "R" and (far := c.across(other, net)):
            if c.is_rail(far):
                found.append(f"{other.ref} to {far}")
                continue
            behind = [f"{p.ref} pin {q.number}" for p, q in c.on(far) if p.ref != other.ref]
            found += [f"{x} through {other.ref}" for x in behind[:4]] or [other.ref]
        elif c.kind(other) in {"U", "J", "Q", "D"} or len(other.pins) > 2:
            name = pin.name.strip("~")
            say = (
                f" ({name})" if name and not name.startswith("Pin_") and name != pin.number else ""
            )
            found.append(f"{other.ref} pin {pin.number}{say}")
        else:
            found.append(other.ref)
    return found


def _is_led(part: Part) -> bool:
    return bool(
        re.search(r"LED", f"{part.lib_id} {part.value} {part.footprint} {part.ref}", re.IGNORECASE)
    )


def direction_of(c: Circuit, part: Part, pin: Pin, net: str | None) -> tuple[Direction, str]:
    """Input or output of the controller, only as far as the circuit shows it."""
    fact = c.pin_fact(part, pin)
    if fact and fact.direction in {"input", "output"}:
        return fact.direction, "datasheet"
    if pin.etype in {"input", "output"}:
        return pin.etype, "symbol"  # type: ignore[return-value]
    if not net:
        return "unknown", ""
    votes: dict[Direction, str] = {}
    near = {net, *(far for p, far in c.neighbours(net, "R") if not c.is_rail(far))}
    for there in sorted(near):
        for other, end in c.on(there):
            if other.ref == part.ref:
                continue
            kind = c.kind(other)
            nets = {c.net(other, p) for p in other.pins} - {None, there}
            if kind == "D" and _is_led(other):
                votes.setdefault("output", f"{other.ref} is an LED")
            elif kind == "SW" and nets and all(c.is_rail(n) for n in nets):
                votes.setdefault("input", f"{other.ref} is a switch to {min(nets)}")
            elif kind == "Q" and c.pin_tokens(other, end) & {"G", "GATE", "B", "BASE"}:
                votes.setdefault("output", f"it drives {other.ref}")
            elif kind == "U":
                far = c.direction(other, end)
                if far == "input":
                    votes.setdefault("output", f"{other.ref} pin {end.number} is an input")
                elif far == "output":
                    votes.setdefault("input", f"{other.ref} pin {end.number} is an output")
                elif far == "bidirectional":
                    votes.setdefault("both", f"{other.ref} pin {end.number} goes both ways")
    role = role_of(c, net)
    if role and role.kind in {"SDA", "SCL"}:
        return "both", "I2C line"
    if not votes and role and role.kind in {"TX", "RX"}:
        # The far end is a connector, so only the name or function of this pin tells.
        return ("output" if role.kind == "TX" else "input"), role.why
    if len(votes) == 1:
        return next(iter(votes.items()))
    return "unknown", ""


def _reserved(c: Circuit, part: Part, pin: Pin, net: str | None) -> tuple[str, str, Cite | None]:
    sheet = c.facts.get(part.ref)
    for fact in [*sheet.pins, *sheet.requirements] if sheet else []:
        if fact.number != pin.number:
            continue
        text = f"{fact.name}. {fact.function}. {fact.requirement}"
        for pattern, what in (
            (_FLASH, "belongs to the flash memory"),
            (_STRAP, "sets the boot mode at reset"),
            (_INPUT_ONLY, "input only"),
        ):
            if pattern.search(text):
                return what, "datasheet", fact.cite
    if pin.etype == "input" and code_of(pin.name):
        return "input only", "symbol", None
    for other, _ in c.on(net):
        if c.kind(other) == "X":
            return f"carries the crystal {other.ref}", "circuit", None
    role = role_of(c, net)
    if role and role.kind in DEBUG and any(c.kind(p) == "J" for p, _ in c.on(net)):
        return "used for programming", "circuit", None
    return "", "", None


def _left(pin: Pin, net: str, why: str) -> LeftOut:
    return LeftOut(number=pin.number, name=pin.name, net=net, why=why)


def _why_left(pin: Pin, code: str | None, supply: bool) -> str:
    if supply:
        return "it is tied to a supply or ground"
    if code:
        return ""
    return "its name states no port or GPIO number"


def controllers(c: Circuit) -> list[Controller]:
    from .wiring import Wiring

    w, found = Wiring(c.design, c.facts), []

    def supply(net: str | None) -> bool:
        return c.is_rail(net) and not (net and w.is_signal(net))

    parts = [(p, f) for p in sorted(c.parts, key=lambda p: p.ref) if (f := family_of(c, p))]
    for part, family in parts:
        rows, left, taken = [], [], set()
        for pin in part.pins:
            name = c.pin_name(part, pin)
            net, code = c.net(part, pin), code_of(pin.name) or code_of(name)
            if names.is_power_pin(name) or names.is_ground_pin(name):
                if net and code:
                    left.append(_left(pin, net, "its name says supply or ground"))
                continue
            if net and (why := _why_left(pin, code, supply(net))):
                left.append(_left(pin, net, why))
            if pin.etype in {"power_in", "power_out", "no_connect"} and not (code and net):
                continue
            if not code and (net is None or supply(net)):
                continue
            way, why = direction_of(c, part, pin, net)
            reserved, by, cite = _reserved(c, part, pin, net)
            if not reserved and (kind := control_kind(name)) and kind[0] == "reset":
                reserved, by = "reset of the chip", "symbol"
            label = ""
            if net and code and not supply(net):
                base = _label(c, part, pin, net) or clean(pin.name) or f"PAD{pin.number}"
                label, count = base, 1
                while label in taken:
                    count += 1
                    label = f"{base}_{count}"
                taken.add(label)
            rows.append(
                PinRow(
                    number=pin.number, name=pin.name, net=net, label=label, code=code, also=_also(pin.name, code) or _also(name, code), direction=way,
                    direction_from=why, on=hangs(c, part, net) if net and not supply(net) else [],
                    reserved=reserved, reserved_from=by, cite=cite,
                )
            )  # fmt: skip
        sheet = c.facts.get(part.ref)
        if sheet and sheet.pins:
            marks = f"Boot, flash and input-only pins are marked where the datasheet of {sheet.mpn} names them."
            if sheet.partly_verified:
                marks += " Its pin table was only partly verified."
        else:
            marks = (
                f"The pins of {part.ref} were not read from a datasheet, so its boot and flash pins are not marked. "
                "Look them up before you use a pin."
            )
        rows.sort(key=lambda r: (r.net is None, _order(r)))
        found.append(
            Controller(
                ref=part.ref,
                value=part.mpn or part.value,
                family=family,
                rows=rows,
                left=left,
                marks=marks,
            )
        )
    return found


def _order(row: PinRow) -> tuple:
    text = row.code or row.name
    return tuple(
        (0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.findall(r"\d+|\D+", text)
    )
