from __future__ import annotations

import math
import re

from ...checks import names
from ...models import Design, Part, PartFacts, Pin
from ..bringup.signals import Role, is_controller, role_of, word
from ..bringup.wiring import Wiring
from .model import Entry, Fit, Pair, Plug, Reason, Thing, Tried, Variant
from .place import NEAR, Grid, grid_of, holes_of, moved, numbered
from .things import BY_ID, PI_HOLES, UNO, UNO_AT, UNO_HOLES, UNO_NAMES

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
}
# A supply within this share of the stated value counts as the same.
MARGIN = 0.1
_PULL = 200_000
_TOLERANT = re.compile(r"5\s?V[- ]?tolerant|tolerates? 5\s?V", re.IGNORECASE)

LIKELY = [
    ("qwiic", r"qwiic|stemma[ _-]?qt|JST_SH.*1x04"), ("stemma4", r"stemma(?![ _-]?qt)|JST_PH.*1x04"), ("grove", r"grove"), ("tc2030", r"TC2030"),
    ("swd10", r"(?=.*2x0?5)(?=.*1\.27)|cortex"), ("pi", r"raspberry|2x20.*2\.54|\bHAT\b"), 
    ("oled", r"oled|ssd1306"), ("bme280", r"bme280"), ("dht", r"dht\d\d"), ("hcsr04", r"sr04|ultrasonic"),
    ("servo", r"servo"), ("uno", r"arduino|\buno\b"),
]  # fmt: skip


def volts(value: float) -> str:
    return f"{value:.3g} V"


class Bench:
    """One board, against which things are held."""

    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self.design = design
        self.w = Wiring(design, facts)
        self.c = self.w.c
        self._roles: dict[str, Role | None] = {}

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
        return [x for n in sorted(self.c.joined(net, 1000)) for x in self.c.chips(n)]

    def supply(self, net: str) -> tuple[str, float | None, str] | None:
        """The supply that a net is, or reaches through a diode, fuse, jumper or switch."""
        rail = self.w.rail(net)
        if rail:
            return net, rail.volts, ""
        seen, queue = {net}, [(net, "")]
        while queue:
            at, through = queue.pop(0)
            for link in self.w.links:
                far = link.b if link.a == at else link.a if link.b == at else None
                if not far or far in seen or self.w.low(far):
                    continue
                seen.add(far)
                says = through or f"{link.what} {link.ref}"
                if found := self.w.rail(far):
                    return far, found.volts, says
                queue.append((far, says))
        return None

    def board_level(self, net: str) -> tuple[float, str] | None:
        """The highest voltage that pull-ups on the board give a signal."""
        best = None
        for part, far in self.w.straps(net):
            level = self.w.level(far)
            if level and (best is None or level > best[0]):
                best = level, f"{part.ref} pulls {net} up to {far}"
        return best

    def chip_level(self, part: Part) -> tuple[float, str] | None:
        """The supply of a chip, if all its supplies with a known voltage are the same."""
        found = {}
        for pin in part.pins:
            net = self.c.net(part, pin)
            if (
                net
                and names.is_power_pin(self.c.pin_name(part, pin))
                and (level := self.w.level(net))
            ):
                found[level] = net
        return next(iter(found.items())) if len(found) == 1 else None

    def tolerant(self, part: Part, pin: Pin) -> bool:
        fact = self.c.pin_fact(part, pin)
        return bool(fact and _TOLERANT.search(f"{fact.function} {fact.requirement}"))

    def offers(self, net: str, role: str) -> bool | None:
        """Whether the chip pin on a net can do this job; False if it can only do the opposite one."""
        can: set[str] = set()
        for part, pin in self.chips(net):
            fact = self.c.pin_fact(part, pin)
            every = [
                *(self.c.functions(part).pins.get(pin.number) or []),
                *(fact.alternates if fact else []),
                *self.c.pin_tokens(part, pin),
            ]
            can |= {k for t in every if (k := word(re.split(r"[_/]", t.upper())[-1]) or word(t))}
        if role in can and OTHER.get(role) not in can:
            return True
        return False if OTHER.get(role) in can and role not in can else None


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
        met = [(t, n, bench.c.net(part, p) if n and (p := part.pin(n)) else None) for t, n in pairs]
        for thing, _, net in met:
            if thing.role == "VCC" and net and not bench.w.low(net):
                found = bench.supply(net)
                self.fed = thing.gives or (found[1] if found else None) or self.fed
        for thing, number, net in met:
            before = len(self.reasons)
            self.pin(thing, number or "?", net)
            states = {r.state for r in self.reasons[before:]}
            state = "no" if "bad" in states else "unknown" if "open" in states else "yes"
            self.pairs.append(
                Pair(number=thing.number, name=thing.name, pin=number or "", net=net, state=state)
            )
        grounds = [net for t, _, net in met if t.role == "GND" and not t.needed]
        if grounds and not any(net and bench.w.low(net) for net in grounds) and not self.bad:
            self.say("bad", "No ground pin of it meets a ground of the board.")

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

    def pin(self, t: Thing, n: str, net: str | None) -> None:
        w, here = self.b.w, f"{self.part.ref} pin {n}"
        its = f"Its pin {t.number} ({t.name})"

        def say(state: str, text: str) -> None:
            self.say(state, text, t, n, net)

        if t.role == "NC":
            return
        if net is None:
            if t.needed:
                say("bad", f"{its} meets {here}, which is not connected.")
            elif t.role == "VREF":
                say("open", f"{its} senses the voltage of the board, but {here} is not connected.")
            return
        ground = w.low(net)
        if t.role == "GND":
            if ground:
                return
            if t.name == "GNDDetect":
                say("note", f"{its} is tied to ground and meets {net}.")
            else:
                kind = "supply" if self.b.supply(net) else "signal"
                say("bad", f"{its} is ground, but {here} is the {kind} {net}.")
            return
        if ground:
            if t.strap:
                return
            what = "a supply" if t.role in {"VCC", "VIN", "VREF"} else "a signal"
            say("bad", f"{its} is {what}, but {here} is ground ({net}).")
            return
        found = self.b.supply(net)
        if t.role in {"VCC", "VIN", "VREF"}:
            self.power(t, net, found, here, its, say)
            return
        # A net behind a switch or a diode may still be a signal.
        rail = found is not None and not found[2]
        if rail:
            if not t.strap:
                say("bad", f"{its} is a signal, but {here} is the supply {net}.")
            return
        self.signal(t, net, here, its, say)
        self.levels(t, net, here, its, say)

    def power(self, t: Thing, net: str, found, here: str, its: str, say) -> None:
        alone = all(p.ref == self.part.ref for p, _ in self.b.c.on(net))
        if alone and (t.gives or t.role != "VCC") and (found is None or found[1] is None):
            return
        if found is None:
            what = "goes nowhere else on the board" if alone else f"is the signal {net}"
            say("bad", f"{its} is a supply, but {here} {what}.")
            return
        far, level, through = found
        via = f" through {through}" if through else ""
        if t.role == "VREF":
            return
        if t.role == "VIN":
            if self.b.w.rail(far).feeds or (level is not None and level <= 5.5):
                say(
                    "bad",
                    f"{its} carries the voltage of the power jack, but {here} is {net}{f' at {volts(level)}' if level else ''}.",
                )
            else:
                say(
                    "open",
                    f"{its} carries the voltage of the power jack. Whether {net} stands it is not known.",
                )
            return
        if t.gives is not None:
            if level is None:
                say("open", f"{its} gives {volts(t.gives)}. The voltage of {net} is not known.")
                return
            drop = 0.8 if through.startswith("diode") else 0.0
            if t.gives > level * (1 + MARGIN) + drop or t.gives < level * (1 - MARGIN):
                say(
                    "bad",
                    f"{its} gives {volts(t.gives)}, but {here} is {net}{via}, which is {volts(level)}.",
                )
                return
            makers = self.b.w.rail(far).feeds
            if makers and not through:
                who = makers[0].ref
                if self.entry.id == "pi" and t.gives < 5:
                    say(
                        "bad",
                        f"{its} is an output of the Raspberry Pi, and {who} feeds {net} too. No supply may be connected to it.",
                    )
                else:
                    say(
                        "note",
                        f"Both {who} and pin {t.number} feed {net}. Use only one of them at a time.",
                    )
            return
        if level is None:
            say("open", f"{its} needs {_window(t)}. The voltage of {net} is not known.")
            return
        if t.low is None or t.high is None:
            say(
                "open",
                f"No voltage is stated for pin {t.number} ({t.name}). {here} gives {volts(level)}.",
            )
        elif level < t.low * (1 - MARGIN / 2) or level > t.high * (1 + MARGIN / 2):
            say("bad", f"{its} takes {_window(t)}, but {here} gives {volts(level)} ({far}{via}).")

    def signal(self, t: Thing, net: str, here: str, its: str, say) -> None:
        role = self.b.role(net)
        chips = self.b.chips(net)
        kind = SAME.get(role.kind, role.kind) if role else None
        mine = SAME.get(t.role, t.role)
        host = self.entry.host and self.entry.id in {"pi", "uno"}
        family = FAMILY.get(mine)
        if not chips and not role:
            if t.needed:
                say("open", f"{net} on {here} goes to no chip, so what it does is not known.")
            return
        if family is None:
            if t.needed and kind in FAMILY and mine != kind:
                say(
                    "open",
                    f"{its} meets {net}, which does the job of {kind}. Nothing says that it may do this one.",
                )
            elif t.needed and not chips:
                say("open", f"{net} on {here} goes to no chip.")
            elif host and kind in {"SDA", "SCL", "MOSI", "MISO", "SCK"}:
                say("note", f"{net} is {kind} and meets {t.name}, which is not the {kind} pin.")
            return
        if family == "serial":
            self.serial(t, net, role, chips, here, its, say, host)
            return
        if kind is None:
            controlled = any(is_controller(self.b.c, p) for p, _ in chips)
            # Any free pin of a controller does these jobs.
            if mine in {"CS", "TRIG", "ECHO"} and controlled or (host and not controlled):
                return
            can = self.b.offers(net, mine)
            if can is False:
                say(
                    "bad",
                    f"{its} needs {mine}, but {_pin(chips)} on {net} can only be {OTHER[mine]}.",
                )
            elif can is None and (t.needed or host or mine in {"CS", "SWO", "MOSI", "MISO", "SCK"}):
                say("open", f"Nothing says that {net} on {here} is {mine}.")
            return
        if kind == mine:
            return
        if FAMILY.get(kind) == family:
            say("bad", f"{its} is {t.name}, but {here} is {net}, the {kind} line ({role.why}).")  # type: ignore[union-attr]
        elif kind in FAMILY and not host:
            say("bad", f"{its} is {mine}, but {here} is {net}, which is {kind}.")
        elif kind in FAMILY:
            say("open", f"{its} is also a free pin. {net} is {kind}: that works only in software.")
        elif not host and t.needed:
            say("open", f"Nothing says that {net} on {here} is {mine}.")

    def serial(
        self, t: Thing, net: str, role: Role | None, chips, here: str, its: str, say, host: bool
    ) -> None:
        kind = role.kind if role else None
        if t.role not in {"TX", "RX"}:
            if t.role == "CTS" and kind == "CTS" or t.role == "RTS" and kind == "RTS":
                say("bad", f"{its} and {net} both have the name {t.role}. The two must cross.")
            return
        ask = "sends" if t.role == "TX" else "receives"
        if kind not in {"TX", "RX"}:
            can = self.b.offers(net, OTHER[t.role])
            if can is False:
                say("bad", f"{its} {ask}, and {_pin(chips)} on {net} can only do the same.")
            elif can is None and not (
                host and not any(is_controller(self.b.c, p) for p, _ in chips)
            ):
                say("open", f"Nothing says whether {net} on {here} sends or receives.")
            return
        controlled = any(is_controller(self.b.c, p) for p, _ in chips)
        if role.sure or controlled:  # type: ignore[union-attr]
            if kind == t.role:
                both = "send" if kind == "TX" else "receive"
                say(
                    "bad",
                    f"{its} {ask}, and so does {net} on {here} ({role.why}). Both {both}: TX must meet RX.",
                )  # type: ignore[union-attr]
            return
        if not (host and not chips):
            say("open", f"{its} {ask}. From which side {net} got its name is not known.")

    def levels(self, t: Thing, net: str, here: str, its: str, say) -> None:
        board = self.b.board_level(net)
        bears = self.v.bears
        if bears is not None and board and board[0] > bears * (1 + MARGIN):
            say("bad", f"{its} stands {volts(bears)}, but {board[1]}, which is {volts(board[0])}.")
            return
        direct = [x for n in sorted(self.b.c.joined(net, 100)) for x in self.b.c.chips(n)]
        for part, pin in direct:
            chip = self.b.chip_level(part)
            if chip is None:
                continue
            level, rail = chip
            way = self.b.c.direction(part, pin) or ""
            if (
                bears is not None
                and level > bears * (1 + MARGIN)
                and t.role not in {"SDA", "SCL"}
                and "in" != way[:2]
                and t.way != "out"
            ):
                state = "bad" if way in {"output", "bidirectional", "tri_state"} else "open"
                say(
                    state,
                    f"{its} stands {volts(bears)}. {part.ref} on {net} runs from {rail} at {volts(level)}.",
                )
                return
            if t.way == "in" or self.b.tolerant(part, pin):
                continue
            stated = self.level
            mine = stated or (self.fed if not self.entry.host else None)
            if not mine or mine <= level * (1 + MARGIN):
                continue
            where = f"{part.ref} pin {pin.number} on {net}, which runs at {volts(level)}"
            if self.entry.host and t.role == "GPIO" and way == "output":
                continue
            if stated and t.role not in {"SDA", "SCL"}:
                say(
                    "bad",
                    f"{its} gives {volts(stated)} to {where}. Nothing says that this pin stands it.",
                )
                return
            say(
                "open",
                f"{its} may be pulled up to {volts(mine)} and meets {where}. Look for a level shifter on the module.",
            )
            return


def _can(state: str) -> str:
    return "It fits" if state == "yes" else "It could fit"


def _pin(chips: list[tuple[Part, Pin]]) -> str:
    return f"{chips[0][0].ref} pin {chips[0][1].number}" if chips else "the chip"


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
        fine = f"It fits, if the print on yours reads {order}." if variant.compare else "It fits."
        headline = fine if state == "yes" else lead
    return Tried(
        variant=variant.id, title=variant.title, state=state, headline=headline, only=only, pairs=held.pairs, reasons=reasons,  # type: ignore[arg-type]
        source=variant.source, read_on=variant.read_on, compare=variant.compare, remark=variant.remark,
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
    if straight.state == "no" and (turned := hold("turned").state) != "no":
        said = f"{_can(turned)} only turned by 180 degrees: its pin 1 on pin {grid.number(0, 0, 'turned')} of {part.ref}."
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
        return _tried(variant, held, shape)
    if ways[back].state != "no":
        if side is None and grid.through:
            said = f"{_can(ways[back].state)} only on the {back} side of the board. On the {want} side the two rows are swapped."
            shape.append(Reason(state="open", text=said))
            return _tried(variant, ways[back], shape, said, back)
        said = f"It would fit only on the {back} side of the board: on the {want} side the two rows are swapped."
        return _tried(variant, held, shape, said, back, "no")
    if hold("turned" if want == plain else "both").state != "no":
        return _tried(
            variant, held, shape, "It could fit only turned by 180 degrees.", "turned", "no"
        )
    return _tried(variant, held, shape)


def _holes(bench: Bench, want: list[tuple[float, float]], what: str) -> list[Reason]:
    have = holes_of(bench.design.board)
    if not have:
        return []
    found, off = 0, []
    for spot in want:
        ref, at = min(have, key=lambda h: math.dist(h[1], spot))
        far = math.dist(at, spot)
        if far <= NEAR:
            found += 1
        elif far <= 5:
            off.append(f"{ref} is {far:.1f} mm off")
    text = f"{found} of {len(want)} mounting holes of the {what} are in place."
    return [
        Reason(
            state="good" if found == len(want) else "note",
            text=text + (f" {', '.join(off)}." if off else ""),
        )
    ]


def _pi_holes(bench: Bench, grid: Grid, plain: bool) -> list[Reason]:
    # Seen from pin 1, the holes lie on the far side of the second row or away from it.
    flip = 1 if grid.hand < 0 else -1
    first = grid.start
    if not plain:
        first = moved((0, 2.54 * grid.hand), grid.start, grid.along)
        flip = -flip
    return _holes(bench, [moved(p, first, grid.along, flip) for p in PI_HOLES], "Raspberry Pi")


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
        if p.ref != part.ref and (g := grid_of(bench.design.board, p)) and g.rows == 1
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

            near, placed = [], 0
            for section, at in UNO_AT.items():
                if section == variant.id:
                    continue
                ends = [spot(at), spot((at[0] + 2.54 * (len(UNO[section]) - 1), at[1]))]
                for ref, g in others.items():
                    if g.columns != len(UNO[section]):
                        continue
                    far = (
                        g.start[0] + (g.columns - 1) * g.pitch * g.along[0],
                        g.start[1] + (g.columns - 1) * g.pitch * g.along[1],
                    )
                    off = min(
                        max(math.dist(a, b) for a, b in zip(ends, pair, strict=True))
                        for pair in ((g.start, far), (far, g.start))
                    )
                    if off <= NEAR:
                        placed += 1
                        near.append(
                            Reason(
                                state="good",
                                text=f"{ref} is where the {UNO_NAMES[section]} socket is.",
                            )
                        )
                    elif off <= 3:
                        near.append(
                            Reason(
                                state="bad",
                                text=f"{ref} is {off:.1f} mm away from the {UNO_NAMES[section]} socket.",
                                refs=[ref],
                            )
                        )
            held = Held(
                bench,
                entry,
                variant,
                _pairs(variant, grid, 1, "turned" if turned else "straight"),
                part,
            )
            holes = _holes(bench, [spot(h) for h in UNO_HOLES], "Uno")
            tried.append((variant, turned, placed, held, [*near, *holes]))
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
        if plain[3].state == "no" and turned[3].state != "no":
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
        same = {"yes": "It fits.", "no": "None of them fits.", "unknown": "That cannot be known."}[
            state
        ]
        said = {t.headline for t in tried}
        return Fit(
            **base, state=state, headline=said.pop() if len(said) == 1 else same, ask=state != "no"
        )
    good = [t.title for t in tried if t.state == "yes"]
    said = (
        f"It depends on which one you have. Fits: {'; '.join(good)}."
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
