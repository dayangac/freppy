from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Hashable
from dataclasses import dataclass

from freppy.models import Board, Part

from .nets import clean_net, pin_order

PinKey = tuple[str, str]

_LISTED = 10


@dataclass(frozen=True)
class Mismatch:
    """A pin that is on different nets on the board and in the schematic."""

    ref: str
    pin: str
    board_net: str | None
    net: str | None
    pads: tuple[tuple[float, float], ...]

    def __str__(self) -> str:
        return (
            f"{self.ref}.{self.pin} is on {self.board_net or 'no net'} on the board "
            f"but on {self.net or 'no net'} in the schematic"
        )


@dataclass(frozen=True)
class Clash:
    """A board net with the pins of schematic net `net`, a name that another board net has."""

    board_net: str
    net: str
    pins: tuple[PinKey, ...]

    def __str__(self) -> str:
        return (
            f"board net {self.board_net} is {self.net} in the schematic, "
            f"but the board has another net {self.net}"
        )


@dataclass(frozen=True)
class Comparison:
    """How the nets of the board relate to those of the schematic, for the pins both have."""

    # Board net, or pin for a pad without a net, to the netlist's name.
    renames: dict[Hashable, str]
    # Old name to new name where the connections match.
    outdated: dict[str, str]
    moved: list[Mismatch]
    clashes: list[Clash]
    pins: frozenset[PinKey]


def listed(lines: list[str]) -> list[str]:
    more = len(lines) - _LISTED
    return lines[:_LISTED] + ([f"and {more} more"] if more > 0 else [])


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
) -> list[tuple[PinKey, Hashable]]:
    """Pins, with their board net, whose net is not the counterpart of their schematic net."""
    pairs = {
        (pin, net): (clean_net(net) if isinstance(net, str) else None, clean_net(wanted[pin]))
        for net, members in on_board.items()
        for pin in members
    }
    shared = Counter(pair for pair in pairs.values() if None not in pair)
    ranked = sorted(shared, key=lambda p: (p[0] != p[1], -shared[p], p))
    left, right = set(), set()
    counterparts = {(None, None)}
    for board_net, net in ranked:
        if board_net not in left and net not in right:
            counterparts.add((board_net, net))
            left.add(board_net)
            right.add(net)
    return [place for place, pair in pairs.items() if pair not in counterparts]


def _same_name(net: Hashable, name: str) -> bool:
    # KiCad numbers the pads of one unconnected pin: "unconnected-(U1-Pad3)_1".
    numbered = name.startswith("unconnected-(") and str(net).startswith(f"{name}_")
    return net == name or numbered


def _in_order(pin: PinKey) -> tuple:
    return pin_order(pin[0]), pin_order(pin[1])


def compare(schematic: list[Part], names: dict[PinKey, str], board: Board) -> Comparison:
    """`names` is the netlist's own name for each pin, "unconnected-(...)" included."""
    wanted = {
        key: names.get(key) or f"unconnected-({part.ref}-Pad{pin.number})"
        for part in schematic
        for pin in part.pins
        for key in [(part.ref, pin.number)]
    }
    # Pads without a net are each on their own.
    on_board: dict[Hashable, set[PinKey]] = defaultdict(set)
    places: dict[tuple[PinKey, Hashable], list[tuple[float, float]]] = defaultdict(list)
    for pad in board.pads:
        key = (pad.ref, pad.number)
        if key in wanted and any(n.endswith(".Cu") for n in pad.layers):
            on_board[pad.net or key].add(key)
            places[key, pad.net or key].append((pad.x, pad.y))

    used = {item.net for item in _items(board) if item.net}
    renames, taken = _renames(on_board, wanted, used)
    # A pad without a net whose name is taken is a pin without its connection.
    clashes = [
        Clash(net, name, tuple(sorted(on_board[net], key=_in_order)))
        for net, name in taken
        if isinstance(net, str)
    ]
    settled = {*renames, *(clash.board_net for clash in clashes)}
    rest = {net: pins for net, pins in on_board.items() if net not in settled}
    moved = _moved(rest, wanted)
    outdated = {}
    for net, pins in on_board.items():
        for pin in sorted(pins, key=_in_order):
            known = pin in names and not _same_name(net, names[pin])
            if known and (net in renames or net in rest and (pin, net) not in moved):
                label = net if isinstance(net, str) else f"{pin[0]}.{pin[1]} without a net"
                outdated[label] = names[pin]
    mismatches = [
        Mismatch(
            *pin,
            clean_net(net) if isinstance(net, str) else None,
            clean_net(wanted[pin]),
            tuple(places[pin, net]),
        )
        for pin, net in sorted(moved, key=lambda m: (_in_order(m[0]), str(m[1])))
    ]
    pins = frozenset(pin for members in on_board.values() for pin in members)
    return Comparison(renames, outdated, mismatches, clashes, pins)


def _items(board: Board) -> list:
    return [*board.pads, *board.tracks, *board.vias, *board.zones, *board.copper]


def reconcile(found: Comparison, board: Board, placed: list[Part]) -> list[str]:
    """Give board nets the netlist's names where both hold the same pins; describe the rest."""
    for item in _items(board):
        if item.net:
            item.net = found.renames.get(item.net, item.net)
    for pad in board.pads:
        if not pad.net:
            pad.net = clean_net(found.renames.get((pad.ref, pad.number)))
    for part in placed:
        for pin in part.pins:
            pin.net = clean_net(found.renames.get(pin.net, pin.net))
    problems = [str(problem) for problem in (*found.moved, *found.clashes)]
    if not problems:
        return []
    return [f"the board is out of step with the schematic: {'; '.join(listed(problems))}"]
