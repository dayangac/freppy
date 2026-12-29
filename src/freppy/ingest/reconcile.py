from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Hashable

from freppy.models import Board, Part

from .nets import clean_net, pin_order

PinKey = tuple[str, str]

_LISTED = 10


def _renames(
    on_board: dict[Hashable, set[PinKey]], wanted: dict[PinKey, str], used: set[str]
) -> tuple[dict[Hashable, str], list[tuple[str, str]]]:
    """Board nets with exactly the pins of a schematic net, and those whose new name is taken."""
    in_schematic: dict[str, set[PinKey]] = defaultdict(set)
    for pins in on_board.values():
        for pin in pins:
            in_schematic[wanted[pin]].add(pin)
    renames = {}
    for net, pins in on_board.items():
        name = wanted[next(iter(pins))]
        if in_schematic[name] == pins:
            renames[net] = name
    clashes = []
    settled = False
    while not settled:
        settled = True
        for net, name in list(renames.items()):
            # Another net keeps this name, so using it here would join the two.
            if name != net and name in used and renames.get(name, name) == name:
                del renames[net]
                clashes.append((net, name))
                settled = False
    return renames, clashes


def _moved(
    on_board: dict[Hashable, set[PinKey]], wanted: dict[PinKey, str]
) -> list[tuple[PinKey, str | None, str | None]]:
    """Pins whose board net is not the counterpart of their schematic net."""
    pins = {
        pin: (clean_net(net) if isinstance(net, str) else None, clean_net(wanted[pin]))
        for net, members in on_board.items()
        for pin in members
    }
    shared = Counter(pair for pair in pins.values() if None not in pair)
    ranked = sorted(shared, key=lambda p: (p[0] != p[1], -shared[p], p))
    left, right = set(), set()
    counterparts = {(None, None)}
    for board_net, net in ranked:
        if board_net not in left and net not in right:
            counterparts.add((board_net, net))
            left.add(board_net)
            right.add(net)
    moved = [(pin, *pair) for pin, pair in pins.items() if pair not in counterparts]
    return sorted(moved, key=lambda m: (pin_order(m[0][0]), pin_order(m[0][1])))


def reconcile(
    schematic: list[Part], names: dict[PinKey, str], board: Board, placed: list[Part]
) -> list[str]:
    """Give board nets the netlist's names where both hold the same pins; describe the rest.

    `names` is the netlist's own name for each pin, "unconnected-(...)" included.
    """
    wanted = {
        key: names.get(key) or f"unconnected-({part.ref}-Pad{pin.number})"
        for part in schematic
        for pin in part.pins
        for key in [(part.ref, pin.number)]
    }
    # Pads without a net are each on their own.
    on_board: dict[Hashable, set[PinKey]] = defaultdict(set)
    for pad in board.pads:
        key = (pad.ref, pad.number)
        if key in wanted and any(n.endswith(".Cu") for n in pad.layers):
            on_board[pad.net or key].add(key)

    items = [*board.pads, *board.tracks, *board.vias, *board.zones, *board.copper]
    used = {item.net for item in items if item.net}
    renames, clashes = _renames(on_board, wanted, used)
    for item in items:
        if item.net:
            item.net = renames.get(item.net, item.net)
    for pad in board.pads:
        if not pad.net:
            pad.net = clean_net(renames.get((pad.ref, pad.number)))
    for part in placed:
        for pin in part.pins:
            pin.net = clean_net(renames.get(pin.net, pin.net))

    clashing = {net for net, _ in clashes if isinstance(net, str)}
    rest = {n: pins for n, pins in on_board.items() if n not in renames and n not in clashing}
    problems = [
        f"{ref}.{number} is on {net or 'no net'} on the board but on {name or 'no net'} "
        "in the schematic"
        for (ref, number), net, name in _moved(rest, wanted)
    ]
    problems += [
        f"board net {net} is {name} in the schematic, but the board has another net {name}"
        for net, name in clashes
        if isinstance(net, str)
    ]
    if not problems:
        return []
    more = f"; and {len(problems) - _LISTED} more" if len(problems) > _LISTED else ""
    return [f"the board is out of step with the schematic: {'; '.join(problems[:_LISTED])}{more}"]
