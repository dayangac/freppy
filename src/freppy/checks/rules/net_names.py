from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from ...models import EditOp, Fix, Part, Pin, PinFact
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule
from .buses import identity, usb_data_swapped
from .capability import function_table, pin_lacks_function
from .direction import serial_reversed

# (kind, unit, line), for example ("I2C", "1", "SDA").
Function = tuple[str, str, str]

_SEP = r"[_.\- ]?"
_START, _END = r"(?<![A-Z0-9])", r"(?![A-Z0-9])"
_FUNCTIONS = [
    ("UART", rf"(?P<low>LP)?US?ART(?P<unit>\d*){_SEP}(?P<line>TX|RX)D?"),
    ("CAN", rf"(?:FD)?CAN(?P<unit>\d*){_SEP}(?P<line>TX|RX)D?"),
    ("I2C", rf"(?P<low>LP|FMP)?I2C(?P<unit>\d*){_SEP}(?P<line>SDA|SCL)"),
    ("SPI", rf"(?P<low>LP)?SPI(?P<unit>\d*){_SEP}(?P<line>MOSI|MISO|SCLK|SCK|CLK)"),
    ("SWD", r"(?P<line>SWDIO|SWD?CLK)"),
    ("SWD", r"SWD[_.\- ](?P<line>DIO|IO|CLK)"),
]
_PATTERNS = [(kind, re.compile(_START + text + _END)) for kind, text in _FUNCTIONS]
_LINES = {"SCLK": "SCK", "CLK": "SCK", "SWDCLK": "SCK", "SWCLK": "SCK", "SWDIO": "DIO", "IO": "DIO"}
# Either end may have given the net its name.
_TWO_VIEWS = {"UART", "CAN"}
_OTHER = {"TX": "RX", "RX": "TX"}


def _named(text: str) -> set[Function]:
    found = set()
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text.upper()):
            groups = match.groupdict()
            line = _LINES.get(match["line"], match["line"])
            unit = (groups.get("low") or "") + (groups.get("unit") or "")
            found.add((kind, unit, line))
    return found


def _offered(pin: Pin, fact: PinFact) -> set[Function]:
    # PDF text can hold stray spaces inside a name, so search it without them too.
    listed = [y for x in (pin.name, fact.name, *fact.alternates) for y in (x, "".join(x.split()))]
    return {f for text in listed for f in _named(text)}


@dataclass(frozen=True)
class _Use:
    pin: Pin
    net: str
    wanted: Function
    offered: set[Function]

    def offers(self, unit: str | None, line: str) -> bool:
        kind = self.wanted[0]
        return any(k == kind and x == line and unit in (None, u) for k, u, x in self.offered)

    @property
    def exact(self) -> bool:
        """The pin has the very function its net names, so the names follow the controller."""
        return bool(self.wanted[1]) and self.wanted in self.offered


def _wrong(uses: list[_Use]) -> list[_Use]:
    """Pins of one bus whose function list contradicts the name of their net."""
    found = []
    for use in uses:
        kind, unit, line = use.wanted
        others = [u for u in uses if u is not use]
        if any(u.exact for u in others):
            right = use.offers(unit, line)
        else:
            right = use.offers(None, line)
            right |= kind in _TWO_VIEWS and use.offers(None, _OTHER[line])
        if not right:
            found.append(use)
    # A bus without a number, on pins that have none of its functions, is probably driven by software.
    on_bus = any(k == u.wanted[0] for u in uses for k, _, _ in u.offered)
    numbered = uses[0].wanted[1] or uses[0].wanted[0] == "SWD"
    return found if on_bus or numbered else []


@rule("net-function-mismatch", "Net name asks for a function the pin lacks", "warning")
def net_function_mismatch(c: Circuit):
    found = list(_mismatches(c))
    if not found:
        return
    hits = [*pin_lacks_function(c), *serial_reversed(c)]
    told = {(x.ref, x.pin) for hit in hits for x in hit.locations}
    for part, kind, unit, uses, *rest in found:
        if wrong := [u for u in uses if (part.ref, u.pin.number) not in told]:
            yield _function_hit(c, part, kind, unit, wrong, *rest)


def _mismatches(c: Circuit) -> Iterator[tuple]:
    for part in c.of_kind("U"):
        named = [(p, net) for p in part.pins if (net := c.net(part, p)) and not names.is_auto(net)]
        named = [(p, net, _named(names.leaf(net))) for p, net in named]
        if not any(wanted for _, _, wanted in named):
            continue
        table, origin = function_table(c, part)
        offers = {n: _offered(p, f) for n, f in table.items() if (p := part.pin(n)) is not None}
        buses: dict[tuple[str, str, str], list[_Use]] = defaultdict(list)
        for pin, net, wanted in named:
            if pin.number not in offers or len(wanted) != 1:
                continue
            (function,) = wanted
            kind, unit, line = function
            able = {
                n for n, found in offers.items() if any((k, x) == (kind, line) for k, _, x in found)
            }
            if not able:
                continue
            # A debug probe has its own port and drives a second one from plain pins.
            if kind == "SWD" and any(
                n in able and n != pin.number and function in w
                for (p, _, w) in named
                for n in [p.number]
            ):
                continue
            prefix = re.split(r"(?:LP|FMP|FD)?(?:US?ART|CAN|I2C|SPI|SW)", net.upper())[0]
            buses[prefix, kind, unit].append(_Use(pin, net, function, offers[pin.number]))
        for (_, kind, unit), uses in buses.items():
            if wrong := _wrong(uses):
                yield part, kind, unit, wrong, table, offers, origin


def _function_hit(
    c: Circuit,
    part: Part,
    kind: str,
    unit: str,
    wrong: list[_Use],
    table: dict[str, PinFact],
    offers: dict[str, set[Function]],
    origin: str,
) -> Hit:
    lines = []
    for use in wrong:
        line = use.wanted[2]
        able = [n for n, found in offers.items() if (kind, unit, line) in found]
        able = able or [
            n for n, found in offers.items() if any((k, x) == (kind, line) for k, _, x in found)
        ]
        hint = ", ".join(f"{n} ({part.pin(n).name})" for n in able[:5])
        lines.append(
            f"Pin {use.pin.number} ({use.pin.name}) is on {use.net}, but the {origin} gives it "
            f"only: {', '.join(table[use.pin.number].alternates[:12])}. Pins with that function: "
            f"{hint}."
        )
    pins = ", ".join(f"{u.pin.number} ({u.pin.name})" for u in wrong)
    asked = "/".join(u.wanted[2] for u in wrong)
    verb = "has" if len(wrong) == 1 else "have"
    return Hit(
        title=f"{part.ref} pin {pins} {verb} no {kind} {asked} function, but the net name asks "
        "for it",
        detail=f"{' '.join(lines)} Ignore this if software drives the line as a plain output, or "
        f"if the name means something else.{c.partly_note(part)}",
        locations=[at(part, u.pin, u.net) for u in wrong],
        evidence=[
            *(c.cite_net(u.net) for u in wrong),
            *(fact.cite for u in wrong if (fact := table[u.pin.number]).cite),
            *([] if origin == "datasheet" else [c.cite_part(part)]),
        ],
        confidence=0.7,
    )


_WORDS = [
    (re.compile(r"HIGH|HI(?![A-Z])"), "H"), (re.compile(r"LOW|LO(?![A-Z])"), "L"),
    (re.compile(r"PLUS"), "+"), (re.compile(r"MINUS|\u2212"), "-"),
]  # fmt: skip
_AMPLIFIER = re.compile(r"amplifier|comparator|op-?amp", re.IGNORECASE)
# Marks that name the two sides of a pair, positive first.
_MARKS = {"+-": "pair", "PN": "pair", "PM": "pair", "HL": "can"}


def _polarity(a: str, b: str) -> tuple[str, bool] | None:
    """("pair" or "can", whether `a` is the positive one) for names that differ only in that mark."""
    left, right = a.upper(), b.upper()
    for pattern, mark in _WORDS:
        left, right = pattern.sub(mark, left), pattern.sub(mark, right)
    if len(left) != len(right):
        return None
    spots = [i for i, (x, y) in enumerate(zip(left, right, strict=True)) if x != y]
    if len(spots) != 1:
        return None
    i = spots[0]
    kind = _MARKS.get(left[i] + right[i]) or _MARKS.get(right[i] + left[i])
    # A letter mark ends its word: CLKP1 is one, PA0 is not. A mark alone names no pair.
    letter = left[i].isalpha()
    if not kind or not re.search(r"[A-Z0-9]", left[:i] + left[i + 1 :]):
        return None
    if letter and (left[i + 1 : i + 2].isalpha() or not left[:i]):
        return None
    return kind, left[i] in "+PH"


def _pin_pair(c: Circuit, part: Part, a: Pin, b: Pin) -> tuple[str, bool] | None:
    """Like `_polarity`, for two pins. H and L count only on CAN pins."""
    found = {
        way
        for x in c.pin_tokens(part, a)
        for y in c.pin_tokens(part, b)
        if (way := _polarity(x, y)) and (way[0] == "pair" or "CAN" in x)
    }
    return found.pop() if len(found) == 1 else None


def _net_pair(a: str, b: str) -> bool | None:
    if names.is_auto(a) or names.is_auto(b) or a.rpartition("/")[0] != b.rpartition("/")[0]:
        return None
    way = _polarity(names.leaf(a), names.leaf(b))
    if not way or (way[0] == "can" and "CAN" not in names.leaf(a).upper()):
        return None
    return way[1]


def _pairs(c: Circuit) -> list[tuple[Part, Pin, Pin, str, bool]]:
    """(part, positive pin, negative pin, kind, crossed) where pins and nets both name a pair."""
    found = []
    for part in c.of_kind("U", "J", "?"):
        if _AMPLIFIER.search(identity(part)):
            continue
        pins = [
            p for p in part.pins
            if (n := c.net(part, p)) and not names.is_auto(n) and not names.is_ground(n)
        ]  # fmt: skip
        by_net: dict[str, list[Pin]] = defaultdict(list)
        for pin in pins:
            by_net[_blank(names.leaf(c.net(part, pin)))].append(pin)
        for group in by_net.values():
            for i, a in enumerate(group):
                for b in group[i + 1 :]:
                    nets = _net_pair(c.net(part, a), c.net(part, b))
                    if nets is None or not (way := _pin_pair(c, part, a, b)):
                        continue
                    plus, minus = (a, b) if way[1] else (b, a)
                    found.append((part, plus, minus, way[0], nets != way[1]))
    return found


def _blank(net: str) -> str:
    """The name without its possible marks, so that only likely partners are compared."""
    return re.sub(r"[+\-\u2212PNMHLIGOWUS]", "", net.upper())


@rule("pair-crossed", "Two lines of a differential pair are crossed", "error")
def pair_crossed(c: Circuit):
    told = {(x.ref, x.pin) for hit in usb_data_swapped(c) for x in hit.locations}
    pairs = _pairs(c)
    straight = {
        frozenset((c.net(part, a), c.net(part, b))) for part, a, b, _, bad in pairs if not bad
    }
    users: dict[frozenset, set[str]] = defaultdict(set)
    for part, a, b, _, _ in pairs:
        users[frozenset((c.net(part, a), c.net(part, b)))].add(part.ref)
    for part, plus, minus, kind, bad in pairs:
        nets = frozenset((c.net(part, plus), c.net(part, minus)))
        if not bad or {(part.ref, plus.number), (part.ref, minus.number)} & told:
            continue
        # When every part agrees with the others, only the two names are exchanged.
        if nets not in straight and len(users[nets]) > 1:
            continue
        high, low = c.net(part, plus), c.net(part, minus)
        can = kind == "can" or "CANH" in plus.name.upper()
        detail = (
            f"Pin {plus.number} ({plus.name}) is on {high} and pin {minus.number} ({minus.name}) "
            f"is on {low}. The pin names and the net names contradict each other. "
        )
        fix = None
        if can:
            detail += "With the two bus lines exchanged the node cannot talk to the bus."
            fix = Fix(
                summary=f"Swap the two nets at {part.ref}",
                edits=[
                    EditOp(op="connect", ref=part.ref, pin=plus.number, net=low),
                    EditOp(op="connect", ref=part.ref, pin=minus.number, net=high),
                ],
            )
        else:
            detail += "Ignore this if the chip or its setup inverts the pair on purpose."
        yield Hit(
            title=f"{part.ref} {plus.name} and {minus.name} are crossed: they are on {high} and "
            f"{low}",
            detail=detail,
            locations=[at(part, plus, high), at(part, minus, low)],
            evidence=[c.cite_net(high), c.cite_net(low)],
            confidence=0.9 if can else 0.7,
            severity="error" if can else "warning",
            fix=fix,
        )
