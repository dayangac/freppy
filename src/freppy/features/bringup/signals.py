from __future__ import annotations

import re
from dataclasses import dataclass

from ...checks import names
from ...checks.circuit import Circuit
from ...models import Part, Pin

# What a word in a pin or net name says the signal is.
_WORDS: list[tuple[str, str]] = [
    (r"SDA\d?|I2C\d?_?SDA|TWDAT?", "SDA"),
    (r"SCL\d?|I2C\d?_?SCL|TWCK", "SCL"),
    (r"MOSI\d?|COPI|PICO", "MOSI"),
    (r"MISO\d?|CIPO|POCI", "MISO"),
    (r"SCK\d?|SCLK\d?|SPI_?CLK", "SCK"),
    (r"N?CS\d?|N?SS\d?|NSS|CSN|CSB|SSEL", "CS"),
    (r"SWDIO|SWDAT|SWDD?IO", "SWDIO"),
    (r"SWCLK|SWDCLK|SWDCK", "SWCLK"),
    (r"SWO|TRACESWO", "SWO"),
    (r"TDI|JTDI", "TDI"),
    (r"TDO|JTDO", "TDO"),
    (r"TMS|JTMS", "TMS"),
    (r"TCK|JTCK", "TCK"),
    (r"N?RE?SE?T(?:_?N|B)?|MCLR|NRST|RSTN?", "RESET"),
    (r"CANH\d?", "CANH"),
    (r"CANL\d?", "CANL"),
    (r"D\+|DP|USBDP|USB_?DP|D_P|UDP", "D+"),
    (r"D-|DM|DN|USBDM|USB_?DM|USB_?DN|D_N|UDM", "D-"),
    (r"N?CTS\d?", "CTS"),
    (r"N?RTS\d?", "RTS"),
    (r"N?DTR", "DTR"),
    (r"PWM\d?", "PWM"),
    (r"TRIG(?:GER)?", "TRIG"),
    (r"ECHO", "ECHO"),
    (r"N?INT\d?|IRQ\d?|N?ALERT", "INT"),
]
_TX = re.compile(r"(?:U?S?ART\d*|LPUART\d*|UART)?_?TX[DO]?\d?")
_RX = re.compile(r"(?:U?S?ART\d*|LPUART\d*|UART)?_?RX[DI]?\d?")
_NOT_UART = re.compile(r"CAN|ETH|RMII|MII|USB|IR|SD|RF|SPDIF|I2S|SAI")
DEBUG = {"SWDIO", "SWCLK", "SWO", "TDI", "TDO", "TMS", "TCK", "UPDI", "PDI", "ISP"}


@dataclass(frozen=True)
class Role:
    """`kind` is seen from the controller: TX leaves it. `sure` means that a pin says so."""

    kind: str
    sure: bool = False
    why: str = ""


def word(text: str) -> str | None:
    """The function in one word or name, or None."""
    text = text.upper().strip("~{}#*")
    for pattern, kind in _WORDS:
        if re.fullmatch(pattern, text):
            return kind
    if not _NOT_UART.search(text):
        if _TX.fullmatch(text):
            return "TX"
        if _RX.fullmatch(text):
            return "RX"
    if text in {"UPDI", "PDI"}:
        return "UPDI"
    return None


def net_word(net: str | None) -> str | None:
    """The function that a net name states, or None if it states none or several."""
    if not net or names.is_auto(net):
        return None
    leaf = re.sub(r"~?\{([^}]*)\}", r"\1", names.leaf(net)).upper()
    if whole := word(leaf):
        return whole
    parts = [p for p in re.split(r"[_\-./\s:]+", leaf) if p]
    if "SWD" in parts:
        if set(parts) & {"CLK", "CK", "C"}:
            return "SWCLK"
        if set(parts) & {"DIO", "IO", "D", "DAT"}:
            return "SWDIO"
    if any(_NOT_UART.fullmatch(re.sub(r"\d+$", "", p)) for p in parts):
        parts = [p for p in parts if not re.fullmatch(r"[TR]XD?\d?", p)]
    # The sign belongs to the name: USB_D+ and USB_D-.
    if leaf.endswith(("D+", "D-")):
        return leaf[-2:]
    found = {k for p in parts if (k := word(p))}
    return found.pop() if len(found) == 1 else None


def is_controller(c: Circuit, part: Part) -> bool:
    from .pins import family_of

    return family_of(c, part) is not None


def pin_word(c: Circuit, part: Part, pin: Pin) -> str | None:
    """The one function that a pin's own name states. A pin with a choice states none."""
    found = {k for t in c.pin_tokens(part, pin) if (k := word(t))}
    if "RESET" in found and len(found) == 1:
        return "RESET"
    ports = [
        t for t in c.pin_tokens(part, pin) if re.fullmatch(r"P[A-K]\d+|GPIO?\d+|IO\d+|P\d+", t)
    ]
    return (
        found.pop() if len(found) == 1 and not (ports and len(c.functions(part).pins) > 0) else None
    )


def uart_side(c: Circuit, part: Part, pin: Pin) -> str | None:
    """TX if the pin can only send, RX if it can only receive, by the functions of a real pin."""
    offered = c.functions(part).pins.get(pin.number) or []
    fact = c.pin_fact(part, pin)
    offered = [*offered, *(fact.alternates if fact else []), *c.pin_tokens(part, pin)]
    found = {k for t in offered if (k := word(t.upper())) in {"TX", "RX"}}
    return found.pop() if len(found) == 1 else None


def _other_bus(c: Circuit, net: str, chips: list[tuple[Part, Pin]]) -> bool:
    """TX and RX of CAN or Ethernet are not a serial port."""
    words = re.split(r"[_\-./\s:]+", names.leaf(net).upper())
    if not names.is_auto(net) and any(_NOT_UART.fullmatch(re.sub(r"\d+$", "", w)) for w in words):
        return True
    return any(
        word(t) in {"CANH", "CANL"} for p, _ in chips for q in p.pins for t in c.pin_tokens(p, q)
    )


def role_of(c: Circuit, net: str | None) -> Role | None:
    """What a signal net does, from the pins on it first and from its name second."""
    if not net:
        return None
    said = net_word(net)
    chips = [x for n in sorted(c.joined(net, 1000)) for x in c.chips(n)]
    pins = {k for part, pin in chips if (k := pin_word(c, part, pin))}
    if pins & {"TX", "RX"} and _other_bus(c, net, chips):
        return None
    ends = [(part, pin, uart_side(c, part, pin)) for part, pin in chips]
    ends = [e for e in ends if e[2]]
    if said in {"TX", "RX"} or pins & {"TX", "RX"}:
        lead = [e for e in ends if is_controller(c, e[0])] or ends
        sides = {e[2] for e in lead}
        if len(sides) == 1:
            part, pin, side = lead[0]
            return Role(side, True, f"{part.ref} pin {pin.number} ({pin.name})")
        return Role(said, False, f"the name of the net {net}") if said else None
    if len(pins) == 1:
        kind = pins.pop()
        part, pin = next(x for x in chips if pin_word(c, *x) == kind)
        return Role(kind, True, f"{part.ref} pin {pin.number} ({pin.name})")
    if said:
        return Role(said, False, f"the name of the net {net}")
    return None
