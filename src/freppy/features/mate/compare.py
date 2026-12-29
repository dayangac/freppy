from __future__ import annotations

import heapq
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import lru_cache

from ...author.symbols import SymbolError, load_symbol
from ...checks import names, values
from ...checks.functions import _sources
from ...models import Design, Part, PartFacts, Pin
from ..bringup.signals import Role, _other_bus, is_controller, net_word, role_of, word
from ..bringup.wiring import Feed, Wiring
from .model import Entry, Fit, Pair, Plug, Reason, Thing, Tried, Variant
from .place import NEAR, Grid, grid_of, holes_of, moved, numbered
from .things import BY_ID, PI_HOLES, UNO, UNO_AT, UNO_HOLES, UNO_NAMES
from .words import CLEAR, NOT_COMPARED

SAME = {"TMS": "SWDIO", "TCK": "SWCLK", "TDO": "SWO"}
FAMILY = {
    "SDA": "I2C", "SCL": "I2C", "TX": "serial", "RX": "serial", "CTS": "serial", "RTS": "serial", "DTR": "serial",
    "MOSI": "SPI", "MISO": "SPI", "SCK": "SPI", "CS": "SPI", "SWDIO": "debug", "SWCLK": "debug", "SWO": "debug", "TDI": "debug",
    "TRIG": "sensor", "ECHO": "sensor", "CANH": "CAN", "CANL": "CAN", "D+": "USB", "D-": "USB",
}  # fmt: skip
OTHER = {
    "SDA": "SCL",
    "SCL": "SDA",
    "TX": "RX",
    "RX": "TX",
    "MOSI": "MISO",
    "MISO": "MOSI",
    "SWDIO": "SWCLK",
    "SWCLK": "SWDIO",
    "CTS": "RTS",
    "RTS": "CTS",
    "D+": "D-",
    "D-": "D+",
    "CANH": "CANL",
    "CANL": "CANH",
}
# Names that people give from either side of a cable, and which way the pin with that name works.
_SENDS = {"TX", "RTS"}
_READS = {"RX", "CTS"}
_DATA_OUT = re.compile(r"(?:S?D_?(?:OUT|O)|SO)\d?")
_DATA_IN = re.compile(r"(?:S?D_?(?:IN|I)|SI)\d?")
# A supply within this share of the stated value counts as the same.
MARGIN = 0.1
# The supply pins that set the level of the other pins, and those that only feed a regulator or a clock.
_IO_SUPPLY = re.compile(r"(?:IOVDD|VDD_?IO|VCC_?IO|VIO|VCCB|VCCA)\d*")
_NOT_LEVEL = re.compile(
    r"VSYS|VIN|V?RAW|VBUS|V?USB|\+?VBAT\w*|BAT\w*|VBACKUP|VPP|VREF\w*|AREF|VCAP\w*|\w*CORE\w*"
)
_STATED = re.compile(r"\+?(\d)V(\d)?(?:_?OUT)?")
_GUARD = re.compile(r"TVS|ESD|USBLC|PRTR|SRV05|Power_Protection", re.IGNORECASE)
_POWER_PLUG = re.compile(r"USB|power|supply|barrel|\bDC\b|\bV?IN\b|input|mains", re.IGNORECASE)
_NO_SOURCE = re.compile(
    r"USB_?A(?!.*plug)|\bout(?:put)?\b|load|Connector_Card|Tag-Connect", re.IGNORECASE
)
_USB = re.compile(r"USB", re.IGNORECASE)
# Boards with a USB plug and a regulator of their own.
_MODULE = re.compile(
    r"MCU_Module|RaspberryPi_Pico|\bPico\b|XIAO|Arduino|\bNano\b|DevKit|Feather|Teensy|QT_?Py|WeMos|D1_mini|NodeMCU|Blue_?Pill",
    re.IGNORECASE,
)
_WAYS = {"": 0, "drop": 1, "hand": 2, "blocked": 3}
_TOLERANT = re.compile(
    r"(?<![\d.,])5(?:\.\d)?\s?V[- ]?tolerant|tolerates? 5(?:\.\d)?\s?V", re.IGNORECASE
)
_LIMITED = re.compile(
    r"\b(?:not?|non|never|none|cannot|without|neither|nor|when|if|except\w*|excluding|only|unless|while|whilst|during|until|"
    r"provided|where|but|however|others?|otherwise|depend\w*|some|disabled?|requires?|must)\b|n['\u2019]t\b",
    re.IGNORECASE,
)
_PIN_NAME = re.compile(
    r"\bP[A-K]\d{1,2}\b|\b(?:GPIO|IO|GP)_?\d{1,2}\b|\bpins?\s+(\w*\d+)\b", re.IGNORECASE
)
# What a signal net may hold without being led on to something that is not looked at.
_PLAIN = {"U", "J", "R", "C", "L", "FB", "F", "D", "TP"}

LIKELY = [
    ("qwiic", r"qwiic|stemma[ _-]?qt|JST_SH.*1x04"), ("stemma4", r"stemma(?![ _-]?qt)|JST_PH.*1x04"), ("grove", r"grove"), ("tc2030", r"TC2030"),
    ("swd10", r"(?=.*2x0?5)(?=.*1\.27)|cortex"), ("pi", r"raspberry|2x20.*2\.54|\bHAT\b"), 
    ("oled", r"oled|ssd1306"), ("bme280", r"bme280"), ("dht", r"dht\d\d"), ("hcsr04", r"sr04|ultrasonic"),
    ("servo", r"servo"), ("uno", r"arduino|\buno\b"),
]  # fmt: skip


def volts(value: float) -> str:
    return f"{value:.3g} V"


@dataclass(frozen=True)
class Reach:
    """A supply that reaches a net. `how` is the worst part on the way: a drop, a switch, or a block."""

    net: str
    level: float | None
    how: str = ""
    through: str = ""
    source: str = ""
    # The voltage was read from the part and not only from the name of the net.
    read: bool = False
    clash: str = ""
    doubt: str = ""
    note: str = ""


@lru_cache(maxsize=512)
def _symbol(lib_id: str | None, mpn: str | None, value: str) -> dict[str, list[str]]:
    """The functions that KiCad's symbol of this chip lists, by the name of the port."""
    part = Part(ref="U", lib_id=lib_id, mpn=mpn, value=value, pins=[])
    for source in _sources(part):
        try:
            pins = load_symbol(source).pins
        except (SymbolError, OSError):
            continue
        found = {}
        for pin in pins:
            first, *more = pin.name.split("/")
            found[first.upper()] = more
        if any(found.values()):
            return found
    return {}


def listed(part: Part, pin: Pin) -> list[str]:
    name = pin.name.split("/")[0].upper()
    if not re.fullmatch(r"P[A-K]\d{1,2}", name):
        return []
    return _symbol(part.lib_id, part.mpn, part.value).get(name, [])


def _data(name: str | None) -> str | None:
    """ "out" for DOUT and SDO, "in" for DIN and SDI, also as one word of a longer name."""
    words = re.split(r"[^A-Z0-9]+", (name or "").upper())
    ways = {w for x in words for w, p in (("out", _DATA_OUT), ("in", _DATA_IN)) if p.fullmatch(x)}
    return ways.pop() if len(ways) == 1 else None


class Bench:
    """One board, against which things are held."""

    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self.design = design
        self.w = Wiring(design, facts)
        self.c = self.w.c
        self._roles: dict[str, Role | None] = {}
        self._busy: set[str] = set()

    def plugs(self) -> list[Plug]:
        found = []
        for part in self.c.parts:
            count = len(numbered(part))
            text = f"{part.lib_id} {part.footprint}"
            if count < 2 or not (
                self.c.kind(part) == "J" or re.search(r"Conn_|PinHeader|PinSocket", text)
            ):
                continue
            nets = [self.c.net(part, p) or "" for p in part.pins if p.number.isdigit()]
            said = f"{part.ref} {part.value} {text}"
            likely = [i for i, p in LIKELY if re.search(p, said, re.IGNORECASE)]
            found.append(Plug(ref=part.ref, value=part.value, pins=count, nets=nets, likely=likely))
        return sorted(
            found, key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p.ref)]
        )  # type: ignore[type-var]

    def part(self, ref: str) -> Part:
        part = next((p for p in self.c.parts if p.ref == ref), None)
        if part is None:
            raise ValueError(f"there is no fitted part {ref} on this board")
        if len(numbered(part)) < 2:
            raise ValueError(f"{ref} has no numbered pins to compare")
        return part

    def role(self, net: str) -> Role | None:
        if net not in self._roles:
            self._roles[net] = role_of(self.c, net)
        return self._roles[net]

    def chips(self, net: str) -> list[tuple[Part, Pin]]:
        found = [x for n in sorted(self.c.joined(net, 1000)) for x in self.c.chips(n)]
        return [x for x in found if not _GUARD.search(f"{x[0].lib_id} {x[0].value}")]

    def supply(self, net: str) -> tuple[str, float | None, str] | None:
        """The supply net that this net is, or is joined to in some way, also a blocked one."""
        if rail := self.w.rail(net):
            return net, rail.volts, ""
        for at, _, through in self._walk(net):
            if at != net and self.w.rail(at):
                return at, self.w.level(at), through
        return None

    def _walk(self, net: str, stop: set[str] | None = None) -> Iterator[tuple[str, int, str]]:
        """Nets joined to this one, the best way first. Diodes count in the direction of the current.

        From the nets in `stop` only closed links lead on.
        """
        queue: list[tuple[int, int, str, str]] = [(0, 0, net, "")]
        seen: set[str] = set()
        while queue:
            rank, steps, at, through = heapq.heappop(queue)
            if at in seen:
                continue
            seen.add(at)
            yield at, rank, through
            for link in self.w.links:
                far = link.a if link.b == at else link.b if link.a == at else None
                if not far or far in seen or self.w.low(far):
                    continue
                step = 2 if link.closed is None else 3 if link.closed is False else 0
                if link.drop:
                    step = 1 if link.b == at else 3
                if step and stop and at in stop:
                    continue
                says = f"{link.what} {link.ref}" if step > rank or not through else through
                heapq.heappush(queue, (max(rank, step), steps + 1, far, says))

    def _makers(self, net: str, but: str) -> list[Reach]:
        """Parts that bring a supply to this net. A chip that runs from the net is none."""
        named = self.w.named_volts(net)
        level = self.w.level(net)
        found = []
        rail = self.w.rail(net)
        for feed in rail.feeds if rail else []:
            if feed.ref in self._busy:
                continue
            own = level if feed.volts is None else feed.volts
            made = Reach(net, own, source=f"{feed.ref} makes it", read=feed.volts is not None)
            if feed.volts and named and not _same(feed.volts, named):
                says = f"{feed.ref} makes {volts(feed.volts)}, but the name of {net} says {volts(named)}."
                made = replace(made, clash=says)
            found.append(self._input(made, feed))
        have = {x.source.split()[0] for x in found} | self._busy
        for part, pin in self.c.on(net):
            if part.ref == but or part.ref in have:
                continue
            kind, text = self.c.kind(part), f"{part.value} {part.lib_id}"
            name = self.c.pin_name(part, pin).upper().strip("~{}")
            if kind == "BT":
                found.append(Reach(net, level, source=f"{part.ref} brings it"))
            elif kind == "J" and _POWER_PLUG.search(text) and not _NO_SOURCE.search(text):
                if not _USB.search(text):
                    found.append(Reach(net, level, source=f"{part.ref} brings it"))
                elif (
                    names.is_power_pin(name)
                    or name.startswith("VBUS")
                    or not re.search(r"[A-Z]", name.replace("PIN_", ""))
                ):
                    # A plug that asks for more than 5 V names its net after it.
                    own = named if named and named > 5.5 else 5.0
                    made = Reach(net, own, source=f"{part.ref} brings it", read=True)
                    if named and named < 4.4:
                        says = f"{part.ref} brings 5 V, but the name of {net} says {volts(named)}."
                        made = replace(made, clash=says)
                    found.append(made)
            elif kind == "U" and _STATED.fullmatch(name) and _MODULE.search(text):
                if name.startswith(("5V", "+5V")):
                    continue
                own = _stated(name)
                made = Reach(net, own, source=f"{part.ref} makes it", read=True)
                clash = named and not _same(own, named)
                says = f"{part.ref} makes {volts(own)}, but the name of {net} says {volts(named or 0)}."
                note = f"{part.ref} makes {volts(own)} only while it has power itself."
                found.append(replace(made, note=note, clash=says if clash else ""))
            elif (
                kind == "U"
                and pin.etype == "power_out"
                and not re.search(r"REF|CAP|VCP|CORE", name)
            ):
                found.append(Reach(net, level, source=f"{part.ref} makes it"))
        return found

    def _input(self, made: Reach, feed: Feed) -> Reach:
        """The same supply, with what is known about the way into its regulator."""
        if self.w.ac(feed.source):
            return made
        self._busy.add(feed.ref)
        try:
            into = self.sources(feed.source, "")
        finally:
            self._busy.discard(feed.ref)
        live = [x for x in into if x.how != "blocked"]
        if live:
            best = live[0]
            hand = best.how == "hand"
            return replace(
                made, how="hand" if hand else "", through=best.through if hand else "",
                doubt=best.doubt, note=best.note,
            )  # fmt: skip
        if into:
            return replace(made, how="blocked", through=into[0].through)
        for at, rank, _ in self._walk(feed.source):
            plug = next((p.ref for p, _ in self.c.on(at) if self.c.kind(p) == "J"), None)
            if plug and rank < 3:
                return replace(made, note=f"{feed.ref} works only if {plug} brings its supply.")
        return replace(
            made, doubt=f"Nothing on the board shows what feeds {feed.ref}, which makes {made.net}."
        )

    def sources(self, net: str, but: str) -> list[Reach]:
        """Everything that feeds this net, the best way first, the blocked ones last."""
        found: list[Reach] = []
        stop: set[str] = set()
        for at, rank, through in self._walk(net, stop):
            made = self._makers(at, but)
            if made:
                stop.add(at)
            how = next(k for k, v in _WAYS.items() if v == rank)
            for x in made:
                worse = _WAYS[x.how] > rank
                found.append(x if worse else replace(x, how=how, through=through))
        return sorted(found, key=lambda x: _WAYS[x.how])

    def clash(self, net: str, found: list[Reach]) -> str:
        """Where the voltage that reaches a net is not the one that its name says."""
        named = self.w.named_volts(net)
        first = None
        for x in found:
            if x.how == "blocked":
                continue
            if x.clash:
                return x.clash
            if x.level is None:
                continue
            drop = 1.2 if x.how == "drop" else 0.0
            if (
                named
                and x.net != net
                and not ((x.level - drop) * (1 - MARGIN) <= named <= x.level * (1 + MARGIN))
            ):
                way = f"{x.through} joins it" if x.through else "it is joined"
                return f"The name of {net} says {volts(named)}, but {way} to {x.net} with {volts(x.level)}."
            if x.how == "":
                if first and not _same(first.level, x.level):
                    return f"{net} is joined to {first.net} with {volts(first.level)} and to {x.net} with {volts(x.level)}."
                first = first or x
        return ""

    def level(self, net: str) -> float | None:
        """The voltage of a supply net, or None if its name and its source do not agree."""
        found = self.sources(net, "")
        if self.clash(net, found):
            return None
        own = self.w.level(net)
        if own is None and found and found[0].how != "blocked":
            own = found[0].level
        if own is None and (way := self.supply(net)):
            own = way[1]
        return own

    def pulls(self, net: str) -> list[tuple[float | None, str, bool]]:
        """Supplies that reach a signal through resistors, diodes and coils: level, words, divided."""
        found, seen, queue = [], {net}, [(net, "")]
        while queue:
            at, by = queue.pop(0)
            divided = any(self.w.low(far) for _, far in self.c.neighbours(at, "R"))
            for part, far in self.c.neighbours(at, "R", "L", "FB", "F", "D"):
                if far in seen or self.w.low(far):
                    continue
                if self.c.kind(part) == "D" and (ends := self.w.diode(part)) and ends[0] == at:
                    continue
                seen.add(far)
                name = f"{by} and {part.ref}" if by else part.ref
                if self.w.rail(far):
                    verb = "pull" if by else "pulls"
                    found.append((self.level(far), f"{name} {verb} {net} up to {far}", divided))
                else:
                    queue.append((far, name))
        return found

    def chip_levels(self, part: Part) -> tuple[list[float], str]:
        """What the signals of a chip may run at, and the net or pin that says so. Empty if unknown."""
        rows = []
        for pin in part.pins:
            name = self.c.pin_name(part, pin).upper().strip("~{}")
            stated = _STATED.fullmatch(name)
            if not stated and not (pin.etype == "power_in" or names.is_power_pin(name)):
                continue
            net = self.c.net(part, pin)
            if self.w.low(net) or names.is_ground_pin(name) or _NOT_LEVEL.fullmatch(name):
                continue
            level = self.level(net) if net else None
            if level is None and stated and not (net and self.clash(net, self.sources(net, ""))):
                level = _stated(name)
            rows.append((name, net or f"its pin {name}", level, net is not None))
        io = [x for x in rows if _IO_SUPPLY.fullmatch(x[0])]
        digital = [x for x in rows if not re.fullmatch(r"AVCC|AVDD|VDDA|VCCA", x[0])]
        used = io or digital or rows
        used = [x for x in used if x[3]] or used
        if not used or any(x[2] is None for x in used):
            return [], ""
        return sorted({x[2] for x in used if x[2] is not None}), used[0][1]

    def grounds(self, net: str) -> set[str]:
        """Grounds that are joined to this one: by a link, a closed jumper or a net tie."""
        seen, queue = {net}, [net]
        pairs = [(k.a, k.b) for k in self.w.links if k.closed and not k.drop]
        for part in self.c.parts:
            if re.search(r"net-?tie", f"{part.lib_id} {part.footprint}", re.IGNORECASE):
                on = [n for p in part.pins if (n := self.c.net(part, p))]
                pairs += [(on[0], x) for x in on[1:]]
        while queue:
            at = queue.pop()
            for a, b in pairs:
                for here, far in ((a, b), (b, a)):
                    if here == at and far not in seen:
                        seen.add(far)
                        queue.append(far)
        return seen

    def tolerant(self, part: Part, pin: Pin) -> bool:
        """Only a plain sentence counts: no negation, no condition, and no other pin in it."""
        fact = self.c.pin_fact(part, pin)
        text = f"{fact.function} {fact.requirement}" if fact else ""
        if not fact or not _TOLERANT.search(text) or _LIMITED.search(text):
            return False
        own = {pin.number.upper(), *(x.upper() for x in self.c.pin_tokens(part, pin))}
        own |= {x.upper() for x in re.split(r"[^A-Za-z0-9]+", f"{pin.name} {fact.name}")}
        return all((m[1] or m[0]).upper().replace("_", "") in own for m in _PIN_NAME.finditer(text))

    def unread(self, net: str) -> list[str]:
        """Parts on a net that may carry a supply, but whose way through is not known."""
        known = {k.ref for k in self.w.links}
        plain = {"U", "J", "R", "C", "TP"}
        parts = {p.ref: p for p, _ in self.c.on(net) if p.ref not in known}
        return sorted(ref for ref, p in parts.items() if self.c.kind(p) not in plain)

    def beyond(self, net: str) -> list[str]:
        """Parts that may lead a signal on to nets that are not looked at."""
        found = set()
        for at in self.c.joined(net, 1000):
            for part, _ in self.c.on(at):
                if self.c.kind(part) not in _PLAIN:
                    found.add(part.ref)
            for part, far in self.c.neighbours(at, "R", "L", "F"):
                if (
                    far not in self.c.joined(net, 1000)
                    and self.c.chips(far)
                    and not (self.w.low(far) or self.w.rail(far))
                ):
                    found.add(part.ref)
        return sorted(found)

    def functions(self, part: Part, pin: Pin) -> set[str]:
        """What a pin can do, by its name, the data sheet and the symbol."""
        fact = self.c.pin_fact(part, pin)
        given = self.c.functions(part).pins.get(pin.number) or listed(part, pin)
        every = [*given, *(fact.alternates if fact else []), *self.c.pin_tokens(part, pin)]
        return {
            k for t in every if (k := word(re.split(r"[_/]", t.upper())[-1]) or word(t.upper()))
        }

    def offers(self, net: str, role: str) -> bool | None:
        """Whether the chips on a net can do this job; False if one can only do the opposite one."""
        found = set()
        for part, pin in self.chips(net):
            can = self.functions(part, pin)
            if role in can and OTHER.get(role) not in can:
                found.add(True)
            elif OTHER.get(role) in can and role not in can:
                found.add(False)
        return False if False in found else True if True in found else None

    def way(self, part: Part, pin: Pin, pair: set[str]) -> str | None:
        """Whether a chip pin sends or reads: "out", "in", or None if that is not known or a choice.

        `pair` holds the two functions that count, such as TX and RX.
        """
        drawn = {"output": "out", "input": "in"}.get(self.c.direction(part, pin) or "")
        found = self.functions(part, pin) & pair
        if len(found) > 1:
            return None
        said = {"out" if found & _SENDS else "in"} if found else set()
        if not found and pair == {"TX", "RX"}:
            said = {x for t in self.c.pin_tokens(part, pin) if (x := _data(t))}
        if drawn and not is_controller(self.c, part):
            said.add(drawn)
        return said.pop() if len(said) == 1 else None


class Held:
    """One variant held against one connector in one way."""

    def __init__(
        self,
        bench: Bench,
        entry: Entry,
        variant: Variant,
        pairs: list[tuple[Thing, str | None]],
        part: Part,
    ) -> None:
        self.b, self.entry, self.v, self.part = bench, entry, variant, part
        self.reasons: list[Reason] = []
        self.pairs: list[Pair] = []
        self.level = variant.level
        self.fed: float | None = None
        fed: set[float] = set()
        met = [(t, n, bench.c.net(part, p) if n and (p := part.pin(n)) else None) for t, n in pairs]
        self.proof: dict[str, str] = {}
        self.noted: set[str] = set()
        for thing, _, net in met:
            if thing.role not in {"VCC", "VREF"}:
                continue
            if net and not bench.w.low(net) and not thing.gives:
                fed |= {bench.level(net)} - {None}  # type: ignore[arg-type]
            elif thing.gives:
                fed.add(thing.gives)
        self.fed = max(fed, default=None)
        self.least = min(fed, default=None)
        # Nets that the thing itself feeds.
        self.given = {n for t, _, on in met if t.gives and on for n in bench.grounds(on)}
        self.met = met
        for thing, number, net in met:
            before, self.proof = len(self.reasons), {}
            need = self.pin(thing, number or "?", net)
            states = {r.state for r in self.reasons[before:]}
            lacks = [x for x in need if x not in self.proof]
            if lacks and not states & {"bad", "open"}:
                text = f"Nothing shows that the {' and the '.join(lacks)} of pin {thing.number} ({thing.name}) is right."
                self.say("open", text, thing, number or "", net)
                states.add("open")
            state = "no" if "bad" in states else "unknown" if "open" in states else "yes"
            why = "; ".join(dict.fromkeys(self.proof.values())) if state == "yes" else ""
            self.pairs.append(
                Pair(
                    number=thing.number, name=thing.name, pin=number or "", net=net, state=state, why=why
                )
            )  # fmt: skip
        grounds = [net for t, _, net in met if t.role == "GND" and not t.needed]
        if grounds and not any(net and bench.w.low(net) for net in grounds) and not self.bad:
            self.say("bad", "No ground pin of it meets a ground of the board.")
        if entry.id != "uno" and not any(t.role == "GND" for t, _, _ in met):
            self.say("open", "Its order names no ground pin.")
        roles = {t.role for t, _, net in met if net}
        lines = [net for t, _, net in met if t.role in {"SDA", "SCL"} and net]
        bus = {"SDA", "SCL"} <= roles and not entry.host and not self.bad
        if bus and not all(bench.pulls(net) for net in lines):
            self.say("note", "SDA or SCL has no pull-up on the board. The module has to have them.")

    @property
    def bad(self) -> int:
        return sum(r.state == "bad" for r in self.reasons)

    @property
    def open(self) -> int:
        return sum(r.state == "open" for r in self.reasons)

    @property
    def state(self) -> str:
        return "no" if self.bad else "unknown" if self.open else "yes"

    def say(
        self,
        state: str,
        text: str,
        thing: Thing | None = None,
        pin: str = "",
        net: str | None = None,
    ) -> None:
        refs = (
            sorted({p.ref for p, _ in self.b.chips(net)})[:6]
            if net and not self.b.w.low(net) and not self.b.w.rail(net)
            else []
        )
        self.reasons.append(
            Reason(
                state=state,
                text=text,
                pin=pin,
                theirs=thing.number if thing else "",
                net=net,
                refs=refs,
            )
        )  # type: ignore[arg-type]

    def alone(self, net: str) -> bool:
        return all(p.ref == self.part.ref or self.b.c.kind(p) == "TP" for p, _ in self.b.c.on(net))

    def once(self, text: str, t: Thing, n: str, net: str | None) -> None:
        if text not in self.noted:
            self.noted.add(text)
            self.say("note", text, t, n, net)

    def pin(self, t: Thing, n: str, net: str | None) -> tuple[str, ...]:
        """Judges one pin and says what has to be shown for it."""
        w, here = self.b.w, f"{self.part.ref} pin {n}"
        its = f"Its pin {t.number} ({t.name})"

        def say(state: str, text: str) -> None:
            self.say(state, text, t, n, net)

        if t.role == "NC":
            self.proof["use"] = "not used"
            return ("use",)
        if net is None:
            if t.needed:
                say("bad", f"{its} meets {here}, which is not connected.")
            elif t.role == "VREF":
                say("open", f"{its} senses the voltage of the board, but {here} is not connected.")
            self.proof["use"] = "not needed"
            return ("use",)
        ground = w.low(net)
        if t.role == "GND":
            if ground:
                self.ground(t, net, here, its, say)
            elif t.name == "GNDDetect":
                say("note", f"{its} is tied to ground and meets {net}.")
                self.proof["ground"] = "detects the plug"
            else:
                kind = "supply" if self.b.supply(net) else "signal"
                say("bad", f"{its} is ground, but {here} is the {kind} {net}.")
            return ("ground",)
        if ground:
            if t.strap:
                self.proof["use"] = "may be tied to ground"
                return ("use",)
            what = "a supply" if t.role in {"VCC", "VIN", "VREF"} else "a signal"
            say("bad", f"{its} is {what}, but {here} is ground ({net}).")
            return ()
        if t.role in {"VCC", "VIN", "VREF"}:
            self.power(t, net, here, its, say)
            return ("supply",)
        if rail := w.rail(net):
            if not t.strap:
                say("bad", f"{its} is a signal, but {here} is the supply {net}.")
            elif rail.volts is None or self.fed is None:
                say("open", f"{its} is tied to {net}. Whether it stands that voltage is not known.")
            elif rail.volts > self.fed * (1 + MARGIN):
                say("open", f"{its} is tied to {net} at {volts(rail.volts)}, above its own supply.")
            else:
                self.proof["use"] = "may be tied to its supply"
            return ("use",)
        if self.alone(net) and not t.needed:
            self.proof["use"] = "goes nowhere else"
            return ("use",)
        self.signal(t, net, here, its, say)
        self.levels(t, net, here, its, say)
        return ("job", "level")

    def ground(self, t: Thing, net: str, here: str, its: str, say) -> None:
        """The chips and supplies that the thing meets must use this ground too."""
        joined, c = self.b.grounds(net), self.b.c
        chips = {}
        for other, _, on in self.met:
            if (
                on
                and other.role not in {"GND", "VCC", "VIN", "VREF", "NC"}
                and not self.b.w.rail(on)
            ):
                chips |= {p.ref: p for p, _ in self.b.chips(on) if not self.b.w.low(on)}
        for ref, part in sorted(chips.items()):
            own = {n for p in part.pins if self.b.w.low(n := c.net(part, p))}
            if not own:
                say("open", f"The ground of {ref} is not known, so nothing shows that it is {net}.")
                return
            if not own & joined:
                say(
                    "open",
                    f"{here} is {net}, but the ground of {ref} is {min(own)}. Nothing on the board joins the two.",
                )
                return
        for other, _, on in self.met:
            rail = self.b.w.rail(on) if other.role in {"VCC", "VREF"} else None
            if rail and rail.ground and rail.ground not in joined:
                say(
                    "open",
                    f"{here} is {net}, but {on} belongs to {rail.ground}. Nothing joins the two.",
                )
                return
        every = [n for n in c.net_names if self.b.w.low(n) and c.on(n)]
        if chips or all(n in joined for n in every):
            self.proof["ground"] = (
                f"ground of {', '.join(sorted(chips)[:2])}" if chips else "the one ground"
            )
        else:
            say(
                "open",
                f"This board has several grounds. Nothing shows that {net} is the right one.",
            )

    def power(self, t: Thing, net: str, here: str, its: str, say) -> None:
        alone = self.alone(net)
        own = self.b.w.level(net)
        if alone and own is None and (t.gives or t.role == "VIN"):
            self.proof["supply"] = "goes nowhere else"
            return
        if t.gives is not None:
            self.gives(t, net, here, its, say)
            return
        if t.role == "VIN":
            found = self.b.supply(net)
            if found is None:
                say("bad", f"{its} is a supply, but {here} is the signal {net}.")
            elif ((rail := self.b.w.rail(found[0])) and rail.feeds) or (
                found[1] is not None and found[1] <= 5.5
            ):
                at = f" at {volts(found[1])}" if found[1] else ""
                say("bad", f"{its} carries the voltage of the power jack, but {here} is {net}{at}.")
            else:
                say(
                    "open",
                    f"{its} carries the voltage of the power jack. Whether {net} stands it is not known.",
                )
            return
        self.takes(t, net, here, its, say, alone)

    def takes(self, t: Thing, net: str, here: str, its: str, say, alone: bool) -> None:
        """A pin that needs a supply: something has to bring it, at the voltage that the name says."""
        named = self.b.w.named_volts(net)
        found = self.b.sources(net, self.part.ref)
        live = [x for x in found if x.how != "blocked"]
        if not live:
            near = self.b.supply(net)
            wrong = named if named is not None else self.b.w.level(net)
            shut = [(x.through, x.net) for x in found]
            if not shut and near and near[2]:
                shut = [
                    (near[2], at)
                    for at, rank, _ in self.b._walk(net)
                    if at == near[0] and rank == 3
                ]
            if wrong is not None and t.low and t.high and not _inside(t, wrong):
                say("bad", f"{its} takes {_window(t)}, but {here} is {net} at {volts(wrong)}.")
            elif shut:
                through, far = shut[0]
                open_ = through.startswith("jumper")
                why = "is open as drawn" if open_ else "blocks in this direction"
                say("bad", f"{its} gets no supply: {through} on the way from {far} to {net} {why}.")
            elif near:
                say(
                    "open",
                    f"{its} needs a supply. Nothing on the board shows what feeds {near[0]}.",
                )
            elif through := [
                p.ref for p, far in self.b.c.neighbours(net, "R") if self.b.w.rail(far)
            ]:
                say("open", f"{its} is a supply, but {here} gets it only through {through[0]}.")
            elif away := self.b.unread(net):
                say(
                    "open",
                    f"{its} needs a supply. {net} goes on through {away[0]}, which is not followed.",
                )
            else:
                what = "goes nowhere else on the board" if alone else f"is the signal {net}"
                say("bad", f"{its} is a supply, but {here} {what}.")
            return
        if clash := self.b.clash(net, found):
            say("bad", f"{its} meets {net}. {clash}")
            return
        way = live[0]
        level = way.level if way.level is not None else named
        if level is None:
            need = "reads the voltage of the board" if t.role == "VREF" else f"needs {_window(t)}"
            say("open", f"{its} {need}. The voltage of {net} is not known.")
            return
        if t.role != "VREF":
            if t.low is None or t.high is None:
                say(
                    "open",
                    f"No voltage is stated for pin {t.number} ({t.name}). {here} gives {volts(level)}.",
                )
                return
            if not _inside(t, level):
                via = f" through {way.through}" if way.through else ""
                say(
                    "bad",
                    f"{its} takes {_window(t)}, but {here} gives {volts(level)} ({way.net}{via}).",
                )
                return
        for x in live[1:]:
            if (
                x.level is None
                or (t.low and t.high and not _inside(t, x.level))
                or (t.role == "VREF" and not _same(x.level, level))
            ):
                much = "an unknown voltage" if x.level is None else volts(x.level)
                say(
                    "open",
                    f"{its} may also get {much} from {x.net}{f' through {x.through}' if x.through else ''}.",
                )
                return
        if way.doubt:
            say("open", f"{its} needs a supply. {way.doubt}")
            return
        if way.how == "drop":
            say(
                "note",
                f"{net} comes through {way.through}, which takes some of the {volts(level)}.",
            )
        elif way.how == "hand":
            say("note", f"{net} has a supply only while {way.through} is on.")
        if way.note:
            self.once(way.note, t, here.rsplit(" ", 1)[-1], net)
        if not way.read:
            who = way.source.split()[0]
            self.once(
                f"Only the name of the net {way.net} says that {who} gives {volts(level)}.",
                t,
                here.rsplit(" ", 1)[-1],
                net,
            )
        verb = "reads " if t.role == "VREF" else ""
        self.proof["supply"] = f"{verb}{volts(level)}, {way.source}"

    def gives(self, t: Thing, net: str, here: str, its: str, say) -> None:
        found = self.b.supply(net)
        if found is None and (away := self.b.unread(net)):
            say(
                "open",
                f"{its} is a supply. {net} goes on through {away[0]}, which is not followed.",
            )
            return
        if found is None:
            say("bad", f"{its} is a supply, but {here} is the signal {net}.")
            return
        far, level, through = found
        link = next((k for k in self.b.w.links if through.endswith(f" {k.ref}")), None)
        if link and (link.closed is False or (link.drop and net == link.b)):
            say("note", f"{its} feeds nothing on the board: {through} is between it and {far}.")
            self.proof["supply"] = "feeds nothing"
            return
        via = f" through {through}" if through else ""
        if level is None:
            say("open", f"{its} gives {volts(t.gives)}. The voltage of {net} is not known.")  # type: ignore[arg-type]
            return
        others = self.b.sources(net, self.part.ref)
        if clash := self.b.clash(net, others):
            say("bad", f"{its} meets {net}. {clash}")
            return
        drop = 0.8 if link and link.drop else 0.0
        if t.gives > level * (1 + MARGIN) + drop or t.gives < level * (1 - MARGIN):  # type: ignore[operator]
            say(
                "bad",
                f"{its} gives {volts(t.gives)}, but {here} is {net}{via}, which is {volts(level)}.",
            )  # type: ignore[arg-type]
            return
        self.proof["supply"] = f"{volts(level)} on both sides"
        # A diode towards the net keeps two supplies apart.
        makers = [x for x in others if x.how in {"", "hand"}]
        if not makers:
            return
        who = makers[0].source.split()[0]
        if self.entry.id == "pi" and t.gives < 5:  # type: ignore[operator]
            say(
                "bad",
                f"{its} is an output of the Raspberry Pi, and {who} feeds {net} too. No supply may be connected to it.",
            )
        else:
            say(
                "note", f"Both {who} and pin {t.number} feed {net}. Use only one of them at a time."
            )

    def signal(self, t: Thing, net: str, here: str, its: str, say) -> None:
        for link in self.b.w.links:
            far = link.b if link.a == net else link.a if link.b == net else None
            tied = far and (self.b.w.low(far) or self.b.w.rail(far))
            if tied and link.closed and not link.drop and not t.strap:
                say("bad", f"{its} is a signal, but {link.what} {link.ref} joins {net} to {far}.")
                return
        role, chips = self.b.role(net), self.b.chips(net)
        kind = SAME.get(role.kind, role.kind) if role else None
        mine = SAME.get(t.role, t.role)
        host = self.entry.host and self.entry.id in {"pi", "uno"}
        family = FAMILY.get(mine)
        where = _pin(chips)
        if not chips:
            if t.needed:
                say("open", f"{net} on {here} goes to no chip, so what it does is not known.")
                return
            if (
                self.b.role(net)
                and family
                and kind != mine
                and FAMILY.get(kind or "") == family
                and family != "serial"
            ):
                say("bad", f"{its} is {t.name}, but {here} is {net}, the {kind} line ({role.why}).")  # type: ignore[union-attr]
                return
            plugs = sorted(
                {
                    p.ref
                    for p, _ in self.b.c.on(net)
                    if self.b.c.kind(p) == "J" and p.ref != self.part.ref
                }
            )
            if away := self.b.beyond(net):
                say("open", f"{net} on {here} goes on through {away[0]}, which is not followed.")
                return
            if plugs:
                self.once(
                    f"Some pins go only to {plugs[0]}. What plugs in there counts too.",
                    t,
                    n=here.rsplit(" ", 1)[-1],
                    net=net,
                )
            self.proof["job"] = "goes to no chip"
            return
        if away := self.b.beyond(net):
            self.once(
                f"{net} also goes to {away[0]}, which is not looked at.",
                t,
                here.rsplit(" ", 1)[-1],
                net,
            )
        controlled = any(is_controller(self.b.c, p) for p, _ in chips)
        if family is None:
            self.free(t, net, kind, chips, controlled, host, here, its, say)
        elif family == "serial":
            self.serial(t, net, role, chips, here, its, say, host)
        elif kind is None:
            # Any free pin of a controller does these jobs, and any free pin of a host.
            if mine in {"CS", "TRIG", "ECHO"} and controlled or (host and not controlled):
                if mine in {"TRIG", "ECHO"}:
                    say(
                        "open",
                        f"Nothing says that {net} on {here} is {mine}. Compare it with the firmware.",
                    )
                    return
                self.proof["job"] = where
                return
            can = self.b.offers(net, mine)
            if can:
                self.proof["job"] = f"{where} can be {mine}"
            elif can is False:
                say("bad", f"{its} needs {mine}, but {where} on {net} can only be {OTHER[mine]}.")
            else:
                say("open", f"Nothing says that {net} on {here} is {mine}.")
        elif kind == mine:
            self.named(t, net, role, mine, here, its, say)
        elif FAMILY.get(kind) == family:
            say("bad", f"{its} is {t.name}, but {here} is {net}, the {kind} line ({role.why}).")  # type: ignore[union-attr]
        elif kind in FAMILY and not host:
            say("bad", f"{its} is {mine}, but {here} is {net}, which is {kind}.")
        elif kind in FAMILY:
            say("open", f"{its} is also a free pin. {net} is {kind}: that works only in software.")
        elif host:
            self.proof["job"] = where
        else:
            say("open", f"Nothing says that {net} on {here} is {mine}.")

    def named(
        self,
        t: Thing,
        net: str,
        role: Role | None,
        mine: str,
        here: str,
        its: str,
        say,
    ) -> None:
        """The right name on a net. The chip pin may still say something else."""
        self.proof["job"] = f"{mine} by {role.why}"  # type: ignore[union-attr]
        if role.sure:  # type: ignore[union-attr]
            return
        can = self.b.offers(net, mine)
        if can is False:
            wrong = _pin(self.b.chips(net))
            say(
                "bad",
                f"{its} needs {mine}. {net} has that name, but {wrong} can only be {OTHER[mine]}.",
            )
        elif can is None:
            say("note", f"Only the name of the net {net} says that {here} is {mine}.")

    def free(
        self,
        t: Thing,
        net: str,
        kind: str | None,
        chips,
        controlled: bool,
        host: bool,
        here: str,
        its: str,
        say,
    ) -> None:
        if t.role == "AREF":
            say("open", f"{its} is a reference voltage and meets {net}.")
        elif t.role == "RESET":
            if kind == "RESET":
                self.proof["job"] = f"reset of {chips[0][0].ref}"
            elif controlled and t.way != "out":
                self.proof["job"] = _pin(chips)
            else:
                say("open", f"Nothing says that {net} on {here} is a reset.")
        elif (mine := _data(t.name)) and (_data(net_leaf(net)) or not controlled):
            self.direction(t, net, mine, {"TX", "RX"}, chips, here, its, say)
        elif t.needed and kind in FAMILY:
            say(
                "open",
                f"{its} meets {net}, which does the job of {kind}. Nothing says that it may do this one.",
            )
        else:
            if host and kind in {"SDA", "SCL", "MOSI", "MISO", "SCK"}:
                say("note", f"{net} is {kind} and meets {t.name}, which is not the {kind} pin.")
            if controlled or host:
                self.proof["job"] = _pin(chips)
            else:
                say("open", f"Nothing says what {_pin(chips)} does with {net} on {here}.")

    def serial(
        self, t: Thing, net: str, role: Role | None, chips, here: str, its: str, say, host: bool
    ) -> None:
        kind = net_word(net) or (role.kind if role else None)
        controlled = any(is_controller(self.b.c, p) for p, _ in chips)
        if t.role == "DTR":
            if kind != "DTR":
                say("note", f"Nothing says that {net} on {here} is meant for {t.name}.")
            self.proof["job"] = f"{_pin(chips)}, not needed for the data"
        elif kind in FAMILY and FAMILY[kind] != "serial":
            say("open", f"{its} is {t.name}, but {net} on {here} is {kind}.")
        elif _other_bus(self.b.c, net, chips):
            say("open", f"{its} is a serial line, but {net} on {here} belongs to another bus.")
        elif (
            host
            and not controlled
            and kind is None
            and not any(self.b.way(p, q, {t.role, OTHER[t.role]}) for p, q in chips)
        ):
            self.proof["job"] = _pin(chips)
        else:
            mine = "out" if t.role in _SENDS else "in"
            self.direction(t, net, mine, {t.role, OTHER[t.role]}, chips, here, its, say)

    def direction(
        self, t: Thing, net: str, mine: str, pair: set[str], chips, here: str, its: str, say
    ) -> None:
        """One side sends and the other one reads. Only the chip pins say which; the name of a net does not."""
        must = "TX must meet RX" if t.role in {"TX", "RX"} else "an output must meet an input"
        ways = [(self.b.way(p, q, pair), p, q) for p, q in chips]
        out = [f"{p.ref} pin {q.number} ({q.name})" for way, p, q in ways if way == "out"]
        reads = [f"{p.ref} pin {q.number} ({q.name})" for way, p, q in ways if way == "in"]
        unknown = [p.ref for way, p, _ in ways if way is None]
        if mine == "out" and out:
            say(
                "bad",
                f"{its} sends, and so does {out[0]} on {net}. Both send: {must}.",
            )
        elif mine == "in" and out:
            self.proof["job"] = f"reads from {out[0]}"
        elif unknown:
            named = net_word(net) in _SENDS | _READS or _data(net_leaf(net))
            who = (
                f"The name {net_leaf(net)} does not say who sends."
                if named
                else f"Nothing says whether {net} on {here} sends or receives."
            )
            say("open", f"{who} Compare it with the pin table of {unknown[0]}.")
        elif mine == "in":
            say(
                "bad",
                f"{its} receives, and so does {reads[0]} on {net}. Both receive: {must}.",
            )
        else:
            self.proof["job"] = f"sends to {reads[0]}"

    def levels(self, t: Thing, net: str, here: str, its: str, say) -> None:
        """Both directions: what the thing gives to the chips, and what the board gives to the thing."""
        gives = self.level or self.fed
        hard = self.v.bears is not None
        stands = self.v.bears if hard else self.level or self.least
        two_way = t.role in {"SDA", "SCL"}
        for level, said, divided in self.b.pulls(net):
            if level is None:
                say("open", f"{said}, whose voltage is not known.")
                return
            if stands is not None and level > stands * (1 + MARGIN):
                own = "stands" if hard else "belongs to a thing at"
                sure = hard and not divided
                say(
                    "bad" if sure else "open",
                    f"{its} {own} {volts(stands)}, but {said}, which is {volts(level)}.",
                )
                return
        if gives is None:
            say("open", f"{its} has a signal, and its voltage is not known.")
            return
        for net_at in sorted(self.b.c.joined(net, 1000)):
            share, between = self.share(net, net_at)
            for part, pin in self.b.chips(net_at):
                if self.b.c.net(part, pin) != net_at:
                    continue
                where = f"{part.ref} pin {pin.number} on {net_at}"
                levels, rail = self.b.chip_levels(part)
                way = self.b.c.direction(part, pin) or ""
                if not levels:
                    say(
                        "open",
                        f"{its} works at {volts(gives)} and meets {where}. At which voltage {part.ref} runs is not known.",
                    )
                    return
                if (
                    rail
                    and rail not in self.given
                    and self.b.c.on(rail)
                    and not self.b.sources(rail, "")
                ):
                    self.once(
                        f"Nothing on the board shows what feeds {part.ref}. Its {volts(levels[0])} is only the name of {rail}.",
                        t,
                        here.rsplit(" ", 1)[-1],
                        net,
                    )
                drives = t.way != "in" and not (
                    self.entry.host and t.role == "GPIO" and way == "output"
                )
                if (
                    drives
                    and not (gives <= 5.5 and self.b.tolerant(part, pin))
                    and gives * share > levels[0] * (1 + MARGIN)
                ):
                    at = f"{volts(levels[0])}" + (
                        f" or {volts(levels[-1])}" if len(levels) > 1 else ""
                    )
                    if (
                        self.level
                        and not two_way
                        and not between
                        and gives > levels[-1] * (1 + MARGIN)
                    ):
                        say(
                            "bad",
                            f"{its} gives {volts(gives)} to {where}, which runs at {at}. Nothing says that this pin stands it.",
                        )
                    else:
                        say(
                            "open",
                            f"{its} may give {volts(gives)} to {where}{between}, which runs at {at}. Look for a level shifter on the module.",
                        )
                    return
                takes = t.way != "out" and not two_way and way != "input"
                if takes and levels[-1] > stands * (1 + MARGIN):  # type: ignore[operator]
                    sure = hard and way in {"output", "bidirectional"} and len(levels) == 1
                    say(
                        "bad" if sure else "open",
                        f"{its} works at {volts(stands)}. {part.ref} on {net} runs from {rail} at {volts(levels[-1])}.",
                    )  # type: ignore[arg-type]
                    return
                if takes and levels[-1] < gives * 0.75:
                    self.once(
                        f"{part.ref} gives {volts(levels[-1])} to a thing at {volts(gives)}. Whether its inputs switch at that is not compared.",
                        t,
                        here.rsplit(" ", 1)[-1],
                        net,
                    )
                if t.way != "in" and gives * share < levels[-1] * 0.75:
                    self.once(
                        f"The thing gives {volts(gives * share)} to {part.ref} at {volts(levels[-1])}. Whether that is enough for its inputs is not compared.",
                        t,
                        here.rsplit(" ", 1)[-1],
                        net,
                    )
        self.proof["level"] = f"{volts(gives)} is allowed"

    def share(self, net: str, far: str) -> tuple[float, str]:
        """How much of a voltage arrives behind a series resistor, with a resistor to ground there."""
        if far == net:
            return 1.0, ""
        across = [p for p, n in self.b.c.neighbours(net, "R") if n == far]
        down = [p for p, n in self.b.c.neighbours(far, "R") if self.b.w.low(n)]
        between = f" through {across[0].ref}" if across else ""
        if len(across) == 1 and len(down) == 1:
            top, low = (values.resistance(p[0].value) for p in (across, down))
            if top and low:
                return low / (top + low), between
        return 1.0, between


def net_leaf(net: str) -> str:
    return net if names.is_auto(net) else names.leaf(net)


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= MARGIN * max(a, b)


def _stated(name: str) -> float:
    found = _STATED.fullmatch(name)
    return float(f"{found[1]}.{found[2] or 0}") if found else 0.0


def _pin(chips: list[tuple[Part, Pin]]) -> str:
    return f"{chips[0][0].ref} pin {chips[0][1].number}" if chips else "the chip"


def _inside(t: Thing, level: float) -> bool:
    return t.low * (1 - MARGIN / 2) <= level <= t.high * (1 + MARGIN / 2)  # type: ignore[operator]


def _window(t: Thing) -> str:
    if t.low is None or t.high is None:
        return "a voltage that is not stated"
    return volts(t.low) if t.low == t.high else f"{t.low:g} to {volts(t.high)}"


def _pairs(
    variant: Variant, grid: Grid | None, rows: int, way: str
) -> list[tuple[Thing, str | None]]:
    if grid is None or grid.rows != rows:
        return [(t, t.number) for t in variant.pins]
    if rows == 1:
        return [(t, grid.number(0, i, way)) for i, t in enumerate(variant.pins)]
    return [
        (t, grid.number((int(t.number) - 1) % 2, (int(t.number) - 1) // 2, way))
        for t in variant.pins
    ]


def _count(part: Part, variant: Variant) -> str | None:
    have, want = len(numbered(part)), len(variant.pins)
    return None if have == want else f"{part.ref} has {have} pins and this has {want}."


def _shape(entry: Entry, part: Part, grid: Grid | None) -> list[Reason]:
    """Pitch, rows and the kind of connector."""
    found = []
    text = f"{part.lib_id} {part.footprint}"
    named = bool(entry.plug and re.search(entry.plug, text, re.IGNORECASE))
    if grid and entry.pitch and abs(grid.pitch - entry.pitch) > 0.06:
        found.append(
            Reason(
                state="bad",
                text=f"The pins of {part.ref} are {grid.pitch:.3g} mm apart. This needs {entry.pitch:g} mm.",
            )
        )
    elif entry.plug and not named:
        found.append(
            Reason(
                state="open",
                text=f"The plug is {entry.plug_name}. Nothing says that {part.ref} is that connector.",
            )
        )
    if grid and entry.id != "typed" and grid.rows != entry.rows:
        found.append(
            Reason(
                state="bad",
                text=f"{part.ref} has {grid.rows} row{'s' * (grid.rows > 1)}. This has {entry.rows}.",
            )
        )
    if (
        grid is None
        and entry.id != "typed"
        and (rows := re.search(r"_(\d)x\d\d", text))
        and int(rows[1]) != entry.rows
    ):
        found.append(
            Reason(state="bad", text=f"{part.ref} has {rows[1]} rows. This has {entry.rows}.")
        )
    return found


def _tried(
    variant: Variant,
    held: Held,
    shape: list[Reason],
    headline: str = "",
    only: str = "",
    state: str | None = None,
) -> Tried:
    order = {"bad": 0, "open": 1, "note": 2, "good": 3}
    reasons = sorted([*shape, *held.reasons], key=lambda r: order[r.state])
    worst = {r.state for r in reasons}
    state = state or ("no" if "bad" in worst else "unknown" if "open" in worst else "yes")
    if not headline:
        lead = next(
            (r.text for r in reasons if r.state == {"no": "bad", "unknown": "open"}.get(state)), ""
        )
        order = " ".join(p.name for p in variant.pins)
        fine = f"No fault found, if the print on yours reads {order}." if variant.compare else CLEAR
        headline = fine if state == "yes" else lead
    return Tried(
        variant=variant.id, title=variant.title, state=state, headline=headline, only=only, pairs=held.pairs, reasons=reasons,  # type: ignore[arg-type]
        source=variant.source, read_on=variant.read_on, compare=variant.compare, remark=variant.remark,
        not_compared=NOT_COMPARED if state == "yes" else "",
    )  # fmt: skip


def _wrong_count(variant: Variant, text: str) -> Tried:
    return Tried(
        variant=variant.id, title=variant.title, state="no", headline=text, reasons=[Reason(state="bad", text=text)],
        source=variant.source, read_on=variant.read_on, compare=variant.compare, remark=variant.remark,
    )  # fmt: skip


def _one(
    bench: Bench, part: Part, entry: Entry, variant: Variant, grid: Grid | None, side: str | None
) -> Tried:
    if wrong := _count(part, variant):
        return _wrong_count(variant, wrong)
    shape = _shape(entry, part, grid)
    if any(r.state == "bad" for r in shape):
        return _tried(
            variant, Held(bench, entry, variant, _pairs(variant, None, 1, "straight"), part), shape
        )
    rows = grid.rows if grid and entry.id == "typed" else entry.rows
    if grid is None:
        shape.append(
            Reason(
                state="open",
                text="There is no board with regular pins to compare, so only the pin numbers were compared.",
            )
        )

    elif entry.id == "typed":
        by = " The two rows were compared by pin number." if rows == 2 else ""
        shape.append(
            Reason(
                state="note",
                text=f"The pins of {part.ref} are {grid.pitch:.3g} mm apart. Measure yours.{by}",
            )
        )

    def hold(way: str) -> Held:
        return Held(bench, entry, variant, _pairs(variant, grid, rows, way), part)

    straight = hold("straight")
    if grid is None or entry.join == "cable" or (entry.id == "typed" and rows == 2):
        if (
            grid
            and rows == 2
            and entry.id != "typed"
            and (-1 if grid.side == "top" else 1) != grid.hand
        ):
            shape.append(
                Reason(
                    state="bad",
                    text=f"The two rows of {part.ref} are swapped, as on a footprint for the other side.",
                )
            )
        return _tried(variant, straight, shape)
    if rows == 2:
        return _stacked(bench, part, entry, variant, grid, side, shape, hold)
    if straight.state == "no" and hold("turned").state != "no":
        said = f"It could fit only turned by 180 degrees: its pin 1 on pin {grid.number(0, 0, 'turned')} of {part.ref}."
        return _tried(variant, straight, shape, said, "turned", "no")
    return _tried(variant, straight, shape)


def _stacked(
    bench: Bench,
    part: Part,
    entry: Entry,
    variant: Variant,
    grid: Grid,
    side: str | None,
    shape: list[Reason],
    hold,
) -> Tried:
    """Two rows: from the other side of the board the rows are swapped."""
    plain = "bottom" if grid.hand < 0 else "top"
    other = "top" if plain == "bottom" else "bottom"
    want = side or grid.side
    ways = {plain: hold("straight"), other: hold("mirrored")}
    held = ways[want]
    back = "bottom" if want == "top" else "top"
    if entry.id == "pi":
        shape += _pi_holes(bench, grid, want == plain)
    if held.state != "no":
        if side is None:
            shape.append(Reason(state="note", text=f"Compared for the {want} side of the board."))
        return _tried(variant, held, shape)
    if ways[back].state != "no":
        if side is None and grid.through:
            said = f"It could fit only on the {back} side of the board. On the {want} side the two rows are swapped."
            shape.append(Reason(state="open", text=said))
            return _tried(variant, ways[back], shape, said, back)
        said = f"It could fit only on the {back} side of the board: on the {want} side the two rows are swapped."
        return _tried(variant, held, shape, said, back, "no")
    if hold("turned" if want == plain else "both").state != "no":
        return _tried(
            variant, held, shape, "It could fit only turned by 180 degrees.", "turned", "no"
        )
    return _tried(variant, held, shape)


def _holes(bench: Bench, want: list[tuple[float, float]], what: str) -> list[Reason]:
    have = holes_of(bench.design.board)
    found, off = 0, []
    for spot in want:
        ref, far = min(
            ((h[0], math.dist(h[1], spot)) for h in have), key=lambda x: x[1], default=("", 99)
        )
        if far <= NEAR:
            found += 1
        elif far <= 5:
            off.append((ref, far))
    if off:
        text = ", ".join(f"{ref} is {far:.1f} mm off" for ref, far in off)
        return [
            Reason(
                state="bad",
                text=f"Mounting holes of the {what} are not in place: {text}.",
                refs=[x[0] for x in off],
            )
        ]
    text = f"{found} of {len(want)} mounting holes of the {what} are in place."
    return [Reason(state="good" if found == len(want) else "note", text=text)]


def _pi_holes(bench: Bench, grid: Grid, plain: bool) -> list[Reason]:
    # Seen from pin 1, the holes lie on the far side of the second row or away from it.
    flip = 1 if grid.hand < 0 else -1
    first = grid.start
    if not plain:
        first = moved((0, 2.54 * grid.hand), grid.start, grid.along)
        flip = -flip
    return _holes(bench, [moved(p, first, grid.along, flip) for p in PI_HOLES], "Raspberry Pi")


def _sockets(spot, own: str, others: dict[str, Grid]) -> tuple[list[Reason], int]:
    """Whether the other sockets of an Uno lie where they have to."""
    off: dict[str, dict[str, float]] = {}
    for section, at in UNO_AT.items():
        if section == own:
            continue
        ends = [spot(at), spot((at[0] + 2.54 * (len(UNO[section]) - 1), at[1]))]
        off[section] = {}
        for ref, g in others.items():
            if g.columns != len(UNO[section]):
                continue
            last = (g.columns - 1) * g.pitch
            far = (g.start[0] + last * g.along[0], g.start[1] + last * g.along[1])
            off[section][ref] = min(
                max(math.dist(a, b) for a, b in zip(ends, pair, strict=True))
                for pair in ((g.start, far), (far, g.start))
            )
    placed = {s: ref for s, all_ in off.items() for ref, far in all_.items() if far <= NEAR}
    near = []
    for section, all_ in off.items():
        name = UNO_NAMES[section]
        free = {ref: far for ref, far in all_.items() if ref not in placed.values()}
        if section in placed:
            near.append(
                Reason(state="good", text=f"{placed[section]} is where the {name} socket is.")
            )
        elif free:
            ref = min(free, key=lambda x: free[x])
            text = f"{ref} is {free[ref]:.1f} mm away from the {name} socket."
            near.append(Reason(state="bad", text=text, refs=[ref]))
        else:
            text = (
                f"No connector of this board is the {name} socket, so the place cannot be compared."
            )
            near.append(Reason(state="open", text=text))
    return near, len(placed)


def _uno(bench: Bench, part: Part, entry: Entry, chosen: str | None, grid: Grid | None) -> Fit:
    """The sockets of an Uno are told apart by where they lie."""
    fits = [v for v in entry.variants if chosen in (None, v.id) and not _count(part, v)]
    if not fits:
        counts = "6, 8 or 10 pins" if chosen is None else f"{len(UNO[chosen])} pins"
        return _fit(
            part,
            entry,
            [
                _wrong_count(
                    v, f"{part.ref} has {len(numbered(part))} pins. That socket has {counts}."
                )
                for v in entry.variants
                if chosen in (None, v.id)
            ],
        )
    if grid is None or grid.rows != 1 or abs(grid.pitch - 2.54) > 0.06:
        return _fit(part, entry, [_one(bench, part, entry, v, grid, None) for v in fits], best=True)
    others = {
        p.ref: g
        for p in bench.c.parts
        if p.ref != part.ref
        and (g := grid_of(bench.design.board, p))
        and g.rows == 1
        and abs(g.pitch - 2.54) <= 0.06
    }
    tried = []
    for variant in fits:
        for turned in (False, True):
            along = grid.along if not turned else (-grid.along[0], -grid.along[1])
            last = grid.columns - 1
            start = (
                grid.start
                if not turned
                else (
                    grid.start[0] + last * 2.54 * grid.along[0],
                    grid.start[1] + last * 2.54 * grid.along[1],
                )
            )
            zero = UNO_AT[variant.id]

            def spot(
                p: tuple[float, float], start=start, along=along, zero=zero
            ) -> tuple[float, float]:
                return moved((p[0] - zero[0], p[1] - zero[1]), start, along)

            near, placed = _sockets(spot, variant.id, others)
            held = Held(
                bench,
                entry,
                variant,
                _pairs(variant, grid, 1, "turned" if turned else "straight"),
                part,
            )
            holes = _holes(bench, [spot(h) for h in UNO_HOLES], "Uno")
            rest = Reason(
                state="note",
                text=f"This compares only the pins of {part.ref}. Pick the other sockets too.",
            )
            tried.append((variant, turned, placed, held, [*near, *holes, rest]))
    most = max(t[2] for t in tried)
    if most:
        variant, _, _, held, near = min(
            (t for t in tried if t[2] == most), key=lambda t: (t[3].bad, t[1])
        )
        return _fit(part, entry, [_tried(variant, held, near)])
    found = []
    for variant in fits:
        plain, turned = (
            next(t for t in tried if t[0] is variant and t[1] is k) for k in (False, True)
        )
        fine = turned[3].state != "no" and all(x.state != "bad" for x in turned[4])
        if plain[3].state == "no" and fine:
            found.append(
                _tried(
                    variant,
                    plain[3],
                    plain[4],
                    "It could fit only turned by 180 degrees.",
                    "turned",
                    "no",
                )
            )
        else:
            found.append(_tried(variant, plain[3], plain[4]))
    return _fit(part, entry, found, best=True)


def _fit(part: Part, entry: Entry, tried: list[Tried], best: bool = False) -> Fit:
    rank = {"yes": 0, "unknown": 1, "no": 2}
    if best:
        tried = sorted(tried, key=lambda t: rank[t.state])
        tried = [t for t in tried if t.state == tried[0].state]
    states = {t.state for t in tried}
    base = {"ref": part.ref, "entry": entry.id, "title": entry.title, "tried": tried}
    if len(tried) == 1:
        return Fit(**base, state=tried[0].state, headline=tried[0].headline)
    if len(states) == 1:
        state = tried[0].state
        same = {"yes": CLEAR, "no": "None of them fits.", "unknown": "That cannot be known."}[state]
        said = {t.headline for t in tried}
        return Fit(
            **base, state=state, headline=said.pop() if len(said) == 1 else same, ask=state != "no"
        )
    good = [t.title for t in tried if t.state == "yes"]
    said = (
        f"It depends on which one you have. No fault found with: {'; '.join(good)}."
        if good
        else "It depends on which one you have."
    )
    return Fit(**base, state="unknown", headline=said, ask=True)


def fit(
    bench: Bench, ref: str, entry: Entry | str, variant: str | None = None, side: str | None = None
) -> Fit:
    """Hold one thing against one connector. Without a variant every one is tried."""
    part = bench.part(ref)
    if isinstance(entry, str):
        if entry not in BY_ID:
            raise ValueError(f"unknown thing {entry[:40]!r}; known: {', '.join(BY_ID)}")
        entry = BY_ID[entry]
    if variant is not None and variant not in {v.id for v in entry.variants}:
        raise ValueError(
            f"{entry.title} has no variant {variant[:40]!r}; known: {', '.join(v.id for v in entry.variants)}"
        )
    grid = grid_of(bench.design.board, part)
    if entry.id == "uno":
        return _uno(bench, part, entry, variant, grid)
    tried = [
        _one(bench, part, entry, v, grid, side) for v in entry.variants if variant in (None, v.id)
    ]
    return _fit(part, entry, tried)
