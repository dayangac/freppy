from __future__ import annotations

import re

from ...models import Cite, EditOp, Fix
from .. import names
from ..circuit import Circuit, Conn, at
from ..registry import Hit, rule
from .buses import ROUTABLE, identity, is_transceiver, spoken, tied_uarts, transceiver_side

_CAN_RELEASE = re.compile(
    r"open[- ]?(?:drain|collector)|tri-?state|3-?state|three-?state|hi(?:gh)?-?\s?(?:z\b|impedance)",
    re.IGNORECASE,
)
# Status pins are nearly always open-drain, and bus outputs release when not selected.
_SHARED_NAME = re.compile(
    r"N?(?:INT|IRQ|ALERT|PG|PGOOD|POK|FAULT|FLT|RESET|RST|BUSY|RDY|DRDY|THERM|STAT|CHG|WAKE)\d*"
    r"|MISO|SDO|SO|CIPO|SDA|SCL|V?OUT_?[A-Z]?|VO|SW|LX"
)
_SELECT_PIN = re.compile(r"N?(?:CS|SS|OE|CE|RE|DE|CSB|CSN|SHDN|G)\d*N?")
_SERIAL = re.compile(
    r"(?:LP)?(?P<kind>US?ART|SCI|FDCAN|CAN|TWAI)(?P<unit>\d*)[ _.-]*(?P<side>[TR]X)D?(?![A-Z])"
    r"|U(?P<unit2>\d)(?P<side2>[TR]X)D?"
)
_SERIAL_PEER = re.compile(r"[TR]XD?\d?(?:-?[IO])?|RO|DI|R|D|[TR]\d?IN|[TR]\d?OUT")


def _cites(c: Circuit, *conns: Conn) -> list[Cite]:
    facts = [c.pin_fact(*conn) for conn in conns]
    return [f.cite for f in facts if f and f.cite]


def _claimed(c: Circuit) -> set[str]:
    """Nets already explained by a crossed-serial finding."""
    conns = [conn for pair in tied_uarts(c) for conn in pair]
    conns += [conn for _, *pair in _reversed_links(c) for conn in pair]
    return {net for conn in conns if (net := c.net(*conn))}


def _push_pull(c: Circuit, conn: Conn) -> bool:
    part, pin = conn
    if c.direction(part, pin) != "output" or pin.etype in {"tri_state", "open_collector"}:
        return False
    fact = c.pin_fact(part, pin)
    if fact and _CAN_RELEASE.search(f"{fact.name} {fact.function} {fact.requirement}"):
        return False
    if any(_SHARED_NAME.fullmatch(t) for t in c.pin_tokens(part, pin)):
        return False
    return not any(_SELECT_PIN.fullmatch(t) for p in part.pins for t in c.pin_tokens(part, p))


@rule("output-contention", "Two push-pull outputs drive one net", "error", ["facts"])
def output_contention(c: Circuit):
    claimed = _claimed(c)
    for net in c.net_names:
        if c.is_rail(net) or net in claimed:
            continue
        drivers = [conn for conn in c.chips(net) if _push_pull(c, conn)]
        # KiCad already compares the symbols' own pin types.
        if len({p.ref for p, _ in drivers}) < 2 or not _cites(c, *drivers):
            continue
        listed = " and ".join(f"{p.ref} pin {q.number} ({c.pin_name(p, q)})" for p, q in drivers)
        yield Hit(
            title=f"Two outputs are tied together on {net}",
            detail=f"{listed} both drive {net}. When they disagree they short against each other "
            f"and the level is undefined.{c.mark_note(*drivers)}",
            locations=[at(p, q, net) for p, q in drivers],
            evidence=[c.cite_net(net), *_cites(c, *drivers)],
            confidence=0.85 if len(_cites(c, *drivers)) == len(drivers) else 0.7,
        )


@rule("input-undriven", "Net joins only inputs", "error", ["facts"])
def input_undriven(c: Circuit):
    claimed = _claimed(c)
    for net in c.net_names:
        conns = c.on(net)
        chips = c.chips(net)
        if c.is_rail(net) or net in claimed or len({p.ref for p, _ in chips}) < 2:
            continue
        filters = {p.ref for p, far in c.neighbours(net, "C") if names.is_ground(far)}
        # Connectors, resistors, switches and test points may all bring a driver.
        if any(c.kind(p) != "U" and p.ref not in filters for p, _ in conns):
            continue
        facts = [c.pin_fact(*conn) for conn in chips]
        if not all(f and f.cite and f.direction == "input" for f in facts):
            continue
        if any(
            re.search(r"internal|crystal|oscillat", f"{f.function} {f.requirement}", re.IGNORECASE)
            for f in facts
        ):
            continue
        listed = " and ".join(f"{p.ref} pin {q.number} ({c.pin_name(p, q)})" for p, q in chips)
        absent = sorted({p.ref for p, _ in c.on_with_dnp(net) if p.dnp})
        note = f" {', '.join(absent)} on this net is marked DNP." if absent else ""
        yield Hit(
            title=f"Nothing drives {net}",
            detail=f"{listed} are all inputs, so the net floats and carries no signal.{note}",
            locations=[at(p, q, net) for p, q in chips],
            evidence=[c.cite_net(net), *_cites(c, *chips)],
            confidence=0.65 if absent else 0.85,
        )


def _serial_functions(c: Circuit, conn: Conn) -> set[tuple[str, str, str]]:
    """(CAN or UART, unit, TX or RX) for every serial function a controller pin offers."""
    part, pin = conn
    fact = c.pin_fact(part, pin)
    if fact and fact.cite:
        listed = [pin.name, fact.name, *fact.alternates]
    elif ROUTABLE.search(identity(part)):
        return set()
    elif drawn := c.functions(part).pins.get(pin.number):
        listed = [pin.name, *drawn]
    else:
        return set()
    found = set()
    for text in listed:
        for m in _SERIAL.finditer(text.upper()):
            kind = "CAN" if (m["kind"] or "") in {"CAN", "FDCAN", "TWAI"} else "UART"
            found.add((kind, m["unit"] or m["unit2"] or "", m["side"] or m["side2"]))
    return found


def _from_symbol(c: Circuit, *conns: Conn) -> bool:
    facts = [c.pin_fact(*conn) for conn in conns]
    return not all(f and f.cite for f in facts)


def _peer_way(c: Circuit, conn: Conn) -> str | None:
    fact = c.pin_fact(*conn)
    if fact and fact.direction and fact.cite:
        return fact.direction
    return transceiver_side(c, conn) or c.direction(*conn)


def _channel(c: Circuit, conn: Conn) -> str:
    """TXD1 and RXD1 belong together; TXD and RXD have no number."""
    found = [t for t in sorted(c.pin_tokens(*conn)) if _SERIAL_PEER.fullmatch(t)]
    return re.sub(r"\D", "", found[0]) if found else ""


def _fits(kind: str, near_out: set, near_in: set) -> set[str]:
    """Units whose RX can take the peer's output while their TX feeds its input."""
    receive = {u for k, u, side in near_out if (k, side) == (kind, "RX")}
    send = {u for k, u, side in near_in if (k, side) == (kind, "TX")}
    return receive & send


def _reversed_links(c: Circuit) -> list[tuple[str, Conn, Conn, Conn, Conn]]:
    """(kind, controller TX, peer output, controller RX, peer input) for links wired backwards."""
    links: dict[tuple[str, str, str], dict[str, tuple[Conn, Conn]]] = {}
    for peer in c.of_kind("U"):
        for pin in peer.pins:
            net, way = c.net(peer, pin), _peer_way(c, (peer, pin))
            if not net or way not in {"input", "output"} or c.is_rail(net):
                continue
            if not any(_SERIAL_PEER.fullmatch(t) for t in c.pin_tokens(peer, pin)):
                continue
            for near in sorted(c.joined(net, 1000)):
                for conn in c.chips(near):
                    if conn[0].ref == peer.ref or not _serial_functions(c, conn):
                        continue
                    # Symbol data alone needs a peer whose directions are certain.
                    if _from_symbol(c, conn) and not transceiver_side(c, (peer, pin)):
                        continue
                    key = (conn[0].ref, peer.ref, _channel(c, (peer, pin)))
                    links.setdefault(key, {})[way] = (conn, (peer, pin))
    found = []
    for ends in links.values():
        if len(ends) != 2:
            continue
        (at_out, output), (at_in, input_) = ends["output"], ends["input"]
        out_side, in_side = _serial_functions(c, at_out), _serial_functions(c, at_in)
        # The same two pins often offer a UART in the opposite order.
        kinds = spoken(c, output[0])
        if any(_fits(kind, out_side, in_side) for kind in kinds):
            continue
        for kind in kinds:
            # Any same-kind function on the right side could be used with another unit.
            right = {(kind, "RX")} & {(k, s) for k, _, s in out_side}
            right |= {(kind, "TX")} & {(k, s) for k, _, s in in_side}
            if not right and _fits(kind, in_side, out_side):
                found.append((kind, at_out, output, at_in, input_))
                break
    return found


@rule("serial-reversed", "Serial TX and RX are swapped at the controller", "error")
def serial_reversed(c: Circuit):
    named = {frozenset((ta[0].ref, tb[0].ref)) for ta, tb, _, _ in tied_uarts(c)}
    found: dict[tuple[str, str, str], list[tuple[Conn, Conn, Conn, Conn]]] = {}
    for kind, *ends in _reversed_links(c):
        found.setdefault((kind, ends[0][0].ref, ends[1][0].ref), []).append(tuple(ends))
    for (kind, *refs), channels in found.items():
        if frozenset(refs) not in named:
            yield _reversed_hit(c, kind, channels)


def _reversed_hit(c: Circuit, kind: str, channels: list[tuple[Conn, Conn, Conn, Conn]]) -> Hit:
    chip, peer = channels[0][0][0], channels[0][1][0]
    lines, edits = [], []
    for send, output, receive, input_ in channels:
        lines.append(
            f"{peer.ref} pin {output[1].number} ({c.pin_name(*output)}) is an output but reaches "
            f"{chip.ref} pin {send[1].number}, which offers {kind} TX and no {kind} RX. "
            f"{peer.ref} pin {input_[1].number} ({c.pin_name(*input_)}) is an input and reaches "
            f"the RX pin {receive[1].number}."
        )
        edits += [
            EditOp(op="connect", ref=peer.ref, pin=output[1].number, net=c.net(*input_)),
            EditOp(op="connect", ref=peer.ref, pin=input_[1].number, net=c.net(*output)),
        ]
    conns = [conn for ends in channels for conn in ends]
    drawn = any(_from_symbol(c, send, receive) for send, _, receive, _ in channels)
    origin = c.functions(chip).origin if c.functions(chip).library else "schematic symbol"
    note = f" The pin functions come from the {origin}, not a datasheet." if drawn else ""
    if kind != "CAN":
        note += " Some controllers can swap the two pins in firmware; check before changing it."
    # "Offers no RX" is only as good as the controller's table.
    partly = c.partly_note(chip)
    likely = kind == "CAN" or is_transceiver(c, peer)
    weak = partly or (drawn and kind != "CAN")
    count = f" on {len(channels)} channels" if len(channels) > 1 else ""
    return Hit(
        title=f"{kind} TX and RX are swapped between {chip.ref} and {peer.ref}{count}",
        detail=f"{' '.join(lines)} The link cannot work.{note}{partly}",
        locations=[at(p, q, c.net(p, q)) for p, q in conns],
        evidence=[
            *(c.cite_net(net) for net in dict.fromkeys(c.net(*conn) for conn in conns)),
            *_cites(c, *conns),
            *([c.cite_part(chip)] if drawn else []),
        ],
        confidence=(0.8 if kind == "CAN" else 0.65) if drawn else (0.9 if likely else 0.8),
        severity="warning" if weak else "error",
        fix=None if weak else Fix(summary=f"Swap the two nets at {peer.ref}", edits=edits),
    )
