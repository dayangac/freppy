from __future__ import annotations

import re

from ...models import EditOp, Fix, Part, Pin
from .. import names, values
from ..circuit import Circuit, Conn, at
from ..registry import Hit, rule

_LEVEL_SHIFTER = re.compile(
    r"TXS0|TXB0|PCA9306|LSF0|PCA95[14]|TCA95[14]|GTL2|PI4ULS|ISO15|ADUM|P82B|NTS0|FXMA|LTC43"
    r"|TCA98|TCA41|PCA96(?:0|1)",
    re.IGNORECASE,
)
_SPI_WORDS = re.compile(r"MOSI|MISO|SCLK|SCK|SDI|SDO|SPI|COPI|CIPO|LCD|TFT", re.IGNORECASE)
_INTERNAL_PULL_UP = re.compile(
    r"(?:internal|integrated|built-?in|on-?chip)[^.]*pull-?\s?up", re.IGNORECASE
)
_MCU_USB_DP = re.compile(r"(?:USB|OTG)?_?(?:FS|HS|OTG)?_?(?:D\+|DP|DPLUS)\d?|USB_D[+P]|UDP")
_MCU_USB_DM = re.compile(r"(?:USB|OTG)?_?(?:FS|HS|OTG)?_?(?:D[-−]|DM|DN|DMINUS)\d?|USB_D[-MN]|UDM")


def _i2c_line(text: str) -> str | None:
    match = re.fullmatch(r"(?:.*[_\-. ])?(SDA|SCL)\d?(?:[_\-. ].*)?|I2C\d?(SDA|SCL)", text.upper())
    return (match[1] or match[2]) if match else None


def _i2c_pins(c: Circuit, part: Part) -> dict[str, tuple]:
    """Dedicated SDA and SCL pins of a part running in I2C mode."""
    found = {}
    for pin in part.pins:
        primary = c.pin_tokens(part, pin)
        line = next(
            (x for x in ("SDA", "SCL") if any(re.fullmatch(rf"{x}\d?", t) for t in primary)), None
        )
        if line and (net := c.net(part, pin)) and not _SPI_WORDS.search(names.leaf(net)):
            found.setdefault(line, (pin, net))
        if primary & {"CS", "NCS", "CSB", "CSN", "SS", "DC", "RS", "D/C", "WR"}:
            driven = [p for p, _ in c.on(c.net(part, pin)) if p.ref != part.ref]
            if any(c.kind(p) in {"U", "J"} for p in driven) and not c.is_rail(c.net(part, pin)):
                return {}
    return found if len(found) == 2 and found["SDA"][1] != found["SCL"][1] else {}


def _bus_nets(c: Circuit, net: str) -> set[str]:
    """The line plus its far side through series resistors and pass-transistor level shifters."""
    seen: set[str] = set()
    queue = [net]
    while queue:
        current = queue.pop()
        if current in seen or c.is_rail(current):
            continue
        seen.add(current)
        queue += c.joined(current, 1000)
        for part, pin in c.on(current):
            if c.kind(part) == "Q":
                queue += [n for p in part.pins if p != pin and (n := c.net(part, p))]
    return seen


def _pulled(c: Circuit, net: str) -> bool:
    for line in _bus_nets(c, net):
        for part, far in c.neighbours(line, "R", "?", "D"):
            if not names.is_ground(far) and c.kind(part) != "D":
                return True
        for part, pin in c.on(line):
            if _LEVEL_SHIFTER.search(f"{part.value} {part.mpn} {part.lib_id}"):
                return True
            # Networks and unclassified parts may hold the pull-up.
            if c.kind(part) in {"RN", "?", "JP", "SW"}:
                return True
            fact = c.pin_fact(part, pin)
            text = f"{fact.function} {fact.requirement}" if fact else ""
            if _INTERNAL_PULL_UP.search(text):
                return True
    return False


@rule("i2c-pullup-missing", "I2C line has no pull-up", "error")
def i2c_pullup_missing(c: Circuit):
    lines: dict[str, tuple[str, Part, object]] = {}
    for part in c.of_kind("U"):
        for line, (pin, net) in _i2c_pins(c, part).items():
            lines.setdefault(net, (line, part, pin))
    for net, (line, _, _) in sorted(lines.items()):
        chips = c.chips(net)
        # One chip and a connector is a breakout board; the host side may hold the pull-ups.
        if len({p.ref for p, _ in chips}) < 2 or _pulled(c, net):
            continue
        connector = any(c.kind(p) == "J" for p, _ in c.on(net))
        absent = sorted(p.ref for p, _ in c.on_with_dnp(net) if p.dnp and c.kind(p) == "R")
        note = f" {', '.join(absent)} is marked DNP." if absent else ""
        rails = {c.supply_net(p) for p, _ in chips}
        rail = rails.pop() if len(rails) == 1 else None
        fix = None
        if rail and not absent and not connector:
            fix = Fix(
                summary=f"Add a 4.7k pull-up from {net} to {rail}",
                edits=[c.new_part("R", "4.7k", rail, net)],
            )
        yield Hit(
            title=f"I2C {line} net {net} has no pull-up resistor",
            detail=(
                f"{', '.join(sorted({p.ref for p, _ in chips}))} share {net}, and I2C outputs only "
                "pull low. Without a resistor to the supply the line never returns high and the "
                f"bus does not work, or only marginally on weak internal pull-ups.{note}"
            ),
            locations=[at(p, pin, net) for p, pin in chips],
            evidence=[c.cite_net(net)],
            confidence=0.6 if connector or absent else 0.9,
            fix=fix,
        )


def _uart_side(c: Circuit, conn: Conn) -> str | None:
    part, pin = conn
    sides = {
        match[1]
        for token in c.pin_tokens(part, pin)
        if (match := re.fullmatch(r"(?:L?P?U(?:S?ART)?\d?_?)?([TR]X)D?\d?", token))
    }
    side = sides.pop() if len(sides) == 1 else None
    # Transceivers name their pins after the controller's, so their TXD is an input.
    backwards = {"TX": "input", "RX": "output"}
    return None if side and c.direction(part, pin) == backwards[side] else side


# Their digital functions can be routed to almost any pin, which a pin table does not show.
ROUTABLE = re.compile(r"ESP32|ESP8266|NRF5|RP2040|RP235", re.IGNORECASE)
_INTO = re.compile(r"TXD?\d?|DI?\d?|T\d?IN")
_OUT_OF = re.compile(r"RXD?\d?|RO?\d?|R\d?OUT")
_TRANSCEIVER_PIN = re.compile(
    r"CANH|CANL|CAN_?[HL]|LIN|TXP|TXN|TX[+-]|MDI.*|TXEN|TX_EN|RXDV|TXC|IRED"
)
_TRANSCEIVER = re.compile(
    r"TJA|MCP25|SN65|TCAN|\bCAN\b|\bLIN\b|ISO\d|ADUM|MAX\d*32|\bSP3\d{3}|RS-?(?:232|485)|PHY|SARA|LARA"
    r"|LISA|SIM\d|IrDA|TFDU",
    re.IGNORECASE,
)


def identity(part: Part) -> str:
    return f"{part.value} {part.mpn} {part.lib_id}"


def _bus(c: Circuit, part: Part) -> str | None:
    """The logic side a bus transceiver speaks, when its bus pins prove what it is."""
    found = {re.sub(r"\d+$", "", t) for p in part.pins for t in c.pin_tokens(part, p)}
    if {"CANH", "CANL"} <= found:
        return "CAN"
    return "UART" if "LIN" in found or (found & {"DE", "RE"} and found & {"A", "B"}) else None


def spoken(c: Circuit, part: Part) -> tuple[str, ...]:
    bus = _bus(c, part)
    return (bus,) if bus else ("CAN", "UART")


def transceiver_side(c: Circuit, conn: Conn) -> str | None:
    """Direction of a bus transceiver's logic pin, from its name. Symbols often type it wrongly."""
    part, pin = conn
    if not _bus(c, part):
        return None
    found = c.pin_tokens(part, pin)
    if any(_INTO.fullmatch(t) for t in found):
        return "input"
    return "output" if any(_OUT_OF.fullmatch(t) for t in found) else None


def is_transceiver(c: Circuit, part: Part) -> bool:
    if _TRANSCEIVER.search(f"{part.value} {part.mpn} {part.lib_id}"):
        return True
    return any(_TRANSCEIVER_PIN.fullmatch(t) for p in part.pins for t in c.pin_tokens(part, p))


def tied_uarts(c: Circuit) -> list[tuple[Conn, Conn, Conn, Conn]]:
    """Chip pairs with TX on TX and RX on RX, by pin name: (TX a, TX b, RX a, RX b)."""
    pairs: dict[tuple[str, str], dict[str, tuple[Conn, Conn]]] = {}
    for net in c.net_names:
        if c.is_rail(net):
            continue
        ends = [conn for n in sorted(c.joined(net, 1000)) for conn in c.chips(n)]
        if len(ends) != 2 or ends[0][0].ref == ends[1][0].ref:
            continue
        a, b = sorted(ends, key=lambda conn: conn[0].ref)
        side = _uart_side(c, a)
        if side and side == _uart_side(c, b):
            pairs.setdefault((a[0].ref, b[0].ref), {})[side] = (a, b)
    return [
        (*sides["TX"], *sides["RX"])
        for sides in pairs.values()
        # Only a full TX-TX and RX-RX pair is proof; one alone may be a DCE-style label.
        if len(sides) == 2 and not any(is_transceiver(c, p) for p, _ in sides["TX"])
    ]


@rule("uart-not-crossed", "UART TX is wired to TX", "error")
def uart_not_crossed(c: Circuit):
    for ta, tb, ra, rb in tied_uarts(c):
        tx_net, rx_net = c.net(*tb), c.net(*rb)
        yield Hit(
            title=f"{ta[0].ref} and {tb[0].ref} UART lines are not crossed",
            detail=(
                f"{ta[0].ref} {ta[1].name} drives {tb[0].ref} {tb[1].name}, and both RX pins are "
                "joined. The two outputs fight and neither chip receives data."
            ),
            locations=[at(p, pin, c.net(p, pin)) for p, pin in (ta, tb, ra, rb)],
            evidence=[c.cite_net(c.net(*ta)), c.cite_net(c.net(*ra))],
            confidence=0.85,
            fix=Fix(
                summary=f"Swap TX and RX at {tb[0].ref}",
                edits=[
                    EditOp(op="connect", ref=tb[0].ref, pin=tb[1].number, net=rx_net),
                    EditOp(op="connect", ref=rb[0].ref, pin=rb[1].number, net=tx_net),
                ],
            ),
        )


def usb_side(c: Circuit, conn: Conn) -> str | None:
    found = c.pin_tokens(*conn)
    plus = any(_MCU_USB_DP.fullmatch(t) for t in found)
    minus = any(_MCU_USB_DM.fullmatch(t) for t in found)
    return None if plus == minus else ("+" if plus else "-")


@rule("usb-data-swapped", "USB D+ and D- are swapped", "error")
def usb_data_swapped(c: Circuit):
    crossed: dict[tuple[str, str], dict[str, tuple[Conn, Conn]]] = {}
    for part in c.of_kind("J"):
        for pin in part.pins:
            side, net = usb_side(c, (part, pin)), c.net(part, pin)
            if not side or not net:
                continue
            for chip in [x for n in sorted(c.joined(net, 50)) for x in c.chips(n)]:
                if (other := usb_side(c, chip)) and other != side:
                    crossed.setdefault((part.ref, chip[0].ref), {})[side] = ((part, pin), chip)
    for (plug, chip), sides in crossed.items():
        if len(sides) != 2:
            continue
        (plus, chip_minus), (minus, chip_plus) = sides["+"], sides["-"]
        # Charger chips see D+ and D- shorted together on purpose.
        if c.net(*plus) == c.net(*minus):
            continue
        yield Hit(
            title=f"USB D+ and D- are swapped between {plug} and {chip}",
            detail=(
                f"{plug} D+ reaches {chip} {chip_minus[1].name} and {plug} D- reaches "
                f"{chip} {chip_plus[1].name}. The host will not enumerate the device."
            ),
            locations=[at(p, q, c.net(p, q)) for p, q in (plus, chip_minus, minus, chip_plus)],
            evidence=[c.cite_net(c.net(*plus)), c.cite_net(c.net(*minus))],
            confidence=0.9,
            fix=Fix(
                summary=f"Swap the two USB data nets at {chip}",
                edits=[
                    EditOp(op="connect", ref=chip, pin=pin.number, net=c.net(*other))
                    for (_, pin), other in ((chip_minus, chip_plus), (chip_plus, chip_minus))
                ],
            ),
        )


def _feeds_the_board(c: Circuit, port: Part) -> bool:
    """VBUS goes only into supply inputs, so the port can only be a sink."""
    vbus = {c.net(port, p) for p in port.pins if "VBUS" in c.pin_tokens(port, p)} - {None}
    if len(vbus) != 1:
        return False
    others = [(p, q) for p, q in c.on(vbus.pop()) if p.ref != port.ref]
    inputs = [q for p, q in others if c.kind(p) == "U" and re.match(r"VIN|VI$|IN$", q.name.upper())]
    return bool(inputs) and not any(
        q.etype == "power_out" or c.kind(p) not in {"U", "C", "R", "D"} for p, q in others
    )


def _pull_down_cc(c: Circuit, port: Part, pin: Pin, name: str, net: str | None, ground: str) -> Fix:
    edits = []
    if not net:
        net = c.new_net(f"{port.ref}_{name}")
        edits.append(EditOp(op="connect", ref=port.ref, pin=pin.number, net=net))
    edits.append(c.new_part("R", "5.1k", net, ground))
    return Fix(summary=f"Add a 5.1k pull-down from {name} to {ground}", edits=edits)


def _split_cc(
    c: Circuit, port: Part, pin: Pin, net: str, ground: str | None, pulls: list
) -> Fix | None:
    """Give CC2 its own pull-down when the shared net holds one correct resistor and nothing else."""
    if not ground or len(pulls) != 1 or len(c.on_with_dnp(net)) != 3:
        return None
    if not pulls[0][1] or not 4590 <= pulls[0][1] <= 5610:
        return None
    return _pull_down_cc(c, port, pin, "CC2", None, ground)


_ESD = re.compile(r"USBLC|TPD\d|ESD|PRTR|SP05|IP42|RCLAMP|TVS|SRV05", re.IGNORECASE)


@rule("usb-c-cc", "USB-C CC pin has no valid termination", "error")
def usb_c_cc(c: Circuit):
    for part in c.of_kind("J"):
        cc = {
            name: pin
            for pin in part.pins
            for name in ("CC1", "CC2")
            if name in c.pin_tokens(part, pin)
        }
        if len(cc) != 2 or re.search(r"plug", f"{part.lib_id} {part.value}", re.IGNORECASE):
            continue
        nets = {name: c.net(part, pin) for name, pin in cc.items()}
        ground = c.ground_net(part)
        pulls: dict[str, list[tuple[Part, float | None]]] = {}
        unknown = False
        for name, net in nets.items():
            others = [p for p, _ in c.on(net) if p.ref != part.ref]
            legs = c.neighbours(net, "R") if net else []
            pulls[name] = [
                (p, values.resistance(p.value)) for p, far in legs if names.is_ground(far)
            ]
            passive = {p.ref for p, _ in pulls[name]}
            # Anything else on CC (PD controller, Rp, switch) means the port is managed elsewhere.
            unknown |= any(
                p.ref not in passive
                and c.kind(p) not in {"C", "D", "TP"}
                and not _ESD.search(f"{p.value} {p.lib_id} {p.mpn}")
                for p in others
            )
        if unknown:
            continue
        if nets["CC1"] and nets["CC1"] == nets["CC2"]:
            net = nets["CC1"]
            yield Hit(
                title=f"{part.ref} CC1 and CC2 are tied together",
                detail=(
                    "Each CC pin needs its own 5.1k pull-down. With a shared one, an e-marked "
                    "cable looks like an audio accessory and the charger supplies no power."
                ),
                locations=[at(part, pin, net) for pin in cc.values()],
                evidence=[c.cite_net(net)],
                confidence=0.95,
                fix=_split_cc(c, part, cc["CC2"], net, ground, pulls["CC1"]),
            )
            continue
        for name, pin in cc.items():
            net, other = nets[name], pulls["CC2" if name == "CC1" else "CC1"]
            if not pulls[name]:
                fix = None
                fitted = [p for p, _ in c.on_with_dnp(net) if not p.dnp or c.kind(p) != "R"]
                complete = len(fitted) == len(c.on_with_dnp(net))
                # A pull-down on the other CC pin proves the port is a sink.
                if ground and complete and (other or _feeds_the_board(c, part)):
                    fix = _pull_down_cc(c, part, pin, name, net, ground)
                absent = sorted(p.ref for p, _ in c.on_with_dnp(net) if p.dnp)
                note = f" {', '.join(absent)} is marked DNP." if absent else ""
                yield Hit(
                    title=f"{part.ref} {name} has no 5.1k pull-down",
                    detail=(
                        "A USB-C source turns VBUS on only when it sees 5.1k to ground on CC. "
                        + (
                            "The board will be dead with the plug in one of its two orientations."
                            if other
                            else "The board gets no power from a C-to-C cable."
                        )
                        + note
                    ),
                    locations=[at(part, pin, net)],
                    evidence=[c.cite_net(net) if net else c.cite_part(part)],
                    confidence=0.95 if other else 0.85,
                    fix=fix,
                )
                continue
            if len(pulls[name]) != 1:
                continue
            resistor, ohm = pulls[name][0]
            if ohm is None or 4590 <= ohm <= 5610:
                continue
            yield Hit(
                title=f"{part.ref} {name} pull-down {resistor.ref} is {resistor.value}, not 5.1k",
                detail="A USB-C sink is recognised by 5.1k (10%) to ground on CC. With another "
                "value the source may not turn VBUS on.",
                locations=[at(resistor), at(part, pin, net)],
                evidence=[c.cite_net(net)],
                confidence=0.95,
                fix=Fix(
                    summary=f"Set {resistor.ref} to 5.1k",
                    edits=[EditOp(op="set_value", ref=resistor.ref, value="5.1k")],
                ),
            )
