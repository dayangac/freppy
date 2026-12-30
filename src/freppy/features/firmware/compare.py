from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ...checks import names
from ...checks.circuit import Circuit
from ...models import Design, Part, PartFacts, Pin
from ..bringup.pins import family_of, hangs
from ..bringup.signals import net_word, word
from ..bringup.wiring import Wiring
from .chip import Mapper, Place, boards
from .model import Chip, CodePin, Program, Reason, Result, Row
from .words import NOT_COMPARED, literal, meaning, net_text

NEAR = 1000.0
_PAIRS = [{"SDA", "SCL"}, {"MOSI", "MISO", "SCK", "CS"}, {"TX", "RX"}]
_FAR = {
    "SDI": "MOSI", "DI": "MOSI", "DIN": "MOSI", "SI": "MOSI", "SDO": "MISO", "DO": "MISO", "DOUT": "MISO", "SO": "MISO", "CLK": "SCK",
}  # fmt: skip
_BUSES = {"SDA", "SCL", "MOSI", "MISO", "SCK", "CS", "TX", "RX", "CTS", "RTS"}
_SILENT = re.compile(r"SWDIO|SWCLK|SWO|TDI|TDO|TMS|TCK|RESET|D\+|D-")


@dataclass
class Used:
    """One pin of the code on its place on the chip."""

    pin: CodePin
    place: Place
    at: Pin | None = None
    net: str | None = None
    state: str = ""
    why: str = ""
    found: list[tuple[str, str]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.pin.name or self.pin.raw

    @property
    def roles(self) -> set[str]:
        return {r for r in self.pin.role.split("/") if r}


def controllers(c: Circuit) -> list[tuple[Part, str]]:
    return [(p, f) for p in sorted(c.parts, key=lambda p: p.ref) if (f := family_of(c, p))]


class Match:
    """Holds the pins that a program uses against the nets of one controller."""

    def __init__(self, design: Design, facts: dict[str, PartFacts], part: Part, family: str, program: Program, board: str | None = None):
        self.w = Wiring(design, facts)
        self.c = self.w.c
        self.part, self.program = part, program
        self.map = Mapper(self.c, part, family, program, board)
        self.reasons: list[Reason] = []
        self.used = [Used(p, self.map.place(p)) for p in program.pins]
        self.nets = {n for pin in part.pins if (n := self.c.net(part, pin)) and not self.supply(n) and self.others(n)}
        self._said: dict[str, tuple[set[str], set[str], set[str]]] = {}

    def supply(self, net: str | None) -> bool:
        return self.c.is_rail(net) and not (net and self.w.is_signal(net))

    def others(self, net: str | None) -> list[tuple[Part, Pin]]:
        return [(p, q) for p, q in self.c.on(net) if p.ref != self.part.ref]

    # Each pin.

    def run(self) -> Result:
        if clash := self.map.clash():
            self.say("bad", clash)
        for u in self.used:
            self.locate(u)
        for u in self.used:
            if u.at and u.net and not u.found:
                self.electric(u)
                self.bus(u)
        self.contrary()
        self.halves()
        for u in self.used:
            if u.at and not any(s in {"bad", "open"} for s, _ in u.found):
                self.belongs(u)
        for u in self.used:
            for state, text in u.found:
                self.say(state, text, u)
        self.serial()
        return self.result()

    def say(self, state: str, text: str, u: Used | None = None) -> None:
        self.reasons.append(
            Reason(
                state=state, text=text, pin=self.pin_text(u) if u else "", net=u.net if u else None,
                refs=[self.part.ref] if u else [], file=u.pin.file if u else "", line=u.pin.line if u else 0,
            )
        )  # fmt: skip

    def pin_text(self, u: Used) -> str:
        if not u.at:
            return u.place.code
        return f"{self.part.ref} pin {u.at.number} ({u.place.code})"

    def call(self, u: Used) -> str:
        """How the reader finds this pin in the code."""
        return f"{u.pin.name} ({u.pin.raw})" if u.pin.name and u.pin.name != u.pin.raw else u.pin.raw

    def locate(self, u: Used) -> None:
        place, me = u.place, self.call(u)
        if place.inside:
            u.found.append(("note", f"{me} is {place.inside}, so the board has no net for it."))
            return
        if place.missing:
            what = "module" if self.map.is_module else "chip"
            u.found.append(("bad", f"The code uses {me}, but the {what} {self.part.ref} ({self.part.value}) has no pin {place.code}."))
            return
        if not place.pins:
            u.found.append(("open", f"Where {me} is cannot be said: {place.why}."))
            return
        wired = [(q, n) for q in place.pins if (n := self.c.net(self.part, q))]
        if len({n for _, n in wired}) > 1:
            some = ", ".join(f"pin {q.number} on {n}" for q, n in wired)
            u.found.append(("open", f"{place.code} comes out at several pins of {self.part.ref} with different nets: {some}."))
            return
        u.at, u.net = wired[0] if wired else (place.pins[0], None)
        name = self.c.pin_name(self.part, u.at)
        where = f"pin {u.at.number} of {self.part.ref}"
        # A program that starts SPI or a port without pins takes all of them, needed or not.
        spare = bool(re.match(r"(?:SPI|Serial)", u.pin.about)) and not u.pin.name and u.roles <= {"MISO", "MOSI", "RX", "TX"}
        if names.is_power_pin(name) or names.is_ground_pin(name):
            u.found.append(("bad", f"The code uses {me}, but {where} is the supply pin {name}."))
        elif not u.net or not self.others(u.net):
            what = f"{where} is not connected" if not u.net else f"nothing else is on its net {u.net}"
            debug = re.search(r"SWD|SWO|JT", u.pin.about.upper())
            if debug:
                u.found.append(("note", f"{me} is for programming, and {what}."))
            elif spare:
                u.found.append(("open", f"The code starts {u.pin.about.split()[0]} with its usual pins. {me} is one of them, and {what}."))
            else:
                u.found.append(("bad", f"The code uses {me}, but {what}."))
        elif self.supply(u.net):
            measures = any(re.match(r"analogread|adc", x.what, re.IGNORECASE) for x in u.pin.uses)
            if measures and not names.is_ground(u.net):
                fits = self.wants(u)[0] & meaning(net_text(u.net))[0]
                state, more = ("good", ".") if fits else ("open", ", a supply. Whether that is meant cannot be said.")
                u.found.append((state, f"{me} measures {u.net}{more}"))
            else:
                u.found.append(("bad", f"The code uses {me}, but {where} is tied to {u.net}."))

    def far(self, net: str) -> list[tuple[Part, Pin]]:
        """Pins at the other end, also behind a small resistor."""
        return [(p, q) for n in sorted(self.c.joined(net, NEAR)) if n == net or not self.supply(n) for p, q in self.others(n)]

    def electric(self, u: Used) -> None:
        way, net, me = u.pin.direction, u.net, self.call(u)
        far = self.far(net)
        if way == "output":
            if self.c.direction(self.part, u.at) == "input":
                u.found.append(("bad", f"The code drives {me}, but this pin of {self.part.ref} can only be an input."))
            for p, q in far:
                if self.c.kind(p) == "U" and self.c.direction(p, q) == "output":
                    u.found.append(("bad", f"The code drives {me}, and {p.ref} pin {q.number}{self.named(q)} drives the same net {net}."))
                    return
            for p, _ in self.others(net):
                if self.c.kind(p) == "SW" and (ties := self.ties(p, net)):
                    u.found.append(("bad", f"The code drives {me}, but the switch {p.ref} ties its net {net} to {ties}."))
                    return
        if way == "both" and not u.roles:
            for p, q in far:
                if self.c.kind(p) == "U" and self.c.direction(p, q) in {"output", "input"}:
                    u.found.append(("open", f"The code uses {me} both ways, but {p.ref} pin {q.number}{self.named(q)} goes only one way."))
                    return
        if way == "input" and far:
            takers = [(p, q) for p, q in far if not self.passive(p)]
            if takers and all(self.takes(p, q) for p, q in takers):
                p, q = takers[0]
                u.found.append(("bad", f"The code reads {me}, but on its net {net} nothing gives a signal: {p.ref}{self.named(q)} only takes one."))

    def ties(self, p: Part, net: str) -> str:
        far = {self.c.net(p, q) for q in p.pins} - {None, net}
        return min(far) if far and all(self.supply(n) for n in far) else ""

    @staticmethod
    def named(q: Pin) -> str:
        return f" ({q.name})" if q.name.strip("~") and not q.name.startswith("Pin_") and q.name != q.number else ""

    def passive(self, p: Part) -> bool:
        return self.c.kind(p) in {"R", "C", "L", "FB", "TP"} or p.ref.startswith("TP")

    def is_led(self, p: Part) -> bool:
        return self.c.kind(p) == "D" and bool(re.search(r"LED", f"{p.lib_id} {p.value} {p.footprint}", re.IGNORECASE))

    def takes(self, p: Part, q: Pin) -> bool:
        """This pin surely never gives a signal."""
        kind = self.c.kind(p)
        if kind == "U":
            return self.c.direction(p, q) == "input"
        if kind == "Q":
            return bool(self.c.pin_tokens(p, q) & {"G", "GATE", "B", "BASE"})
        return self.is_led(p)

    # Buses.

    def far_roles(self, p: Part, q: Pin) -> set[str]:
        tokens = self.c.pin_tokens(p, q)
        found = {k for t in tokens if (k := word(t)) in _BUSES}
        if self.c.kind(p) == "U":
            found |= {_FAR[t] for t in tokens if t in _FAR}
        return found

    def bus(self, u: Used) -> None:
        for role in sorted(u.roles & {"SDA", "SCL", "MOSI", "MISO", "SCK", "TX", "RX"}):
            for p, q in self.far(u.net):
                if self.c.kind(p) != "U" or self.is_controller(p):
                    continue
                said = self.far_roles(p, q)
                if role in {"TX", "RX"}:
                    self.serial_end(u, role, p, q, said)
                    continue
                group = next(g for g in _PAIRS if role in g)
                if said and role not in said and (wrong := said & group) and not (role in {"MOSI", "MISO"} and "SDA" in said):
                    u.found.append(("bad", f"The code uses {self.call(u)} as {role}, but {p.ref} pin {q.number}{self.named(q)} on its net {u.net} is {min(wrong)}."))
                elif role in said:
                    u.found.append(("good", f"{self.call(u)} is {role}, and so is {p.ref} pin {q.number}{self.named(q)}."))
            other = net_word(u.net)
            if role not in {"TX", "RX"} and not u.found and other and other != role and any({role, other} <= g for g in _PAIRS):
                u.found.append(("bad", f"The code uses {self.call(u)} as {role}, but its net is {u.net}."))

    def serial_end(self, u: Used, role: str, p: Part, q: Pin, said: set[str]) -> None:
        """TX goes to RX. The direction of the far pin counts before its name."""
        way, me = self.c.direction(p, q), self.call(u)
        want = "input" if role == "TX" else "output"
        ends = said & {"TX", "RX"}
        if not ends:
            return
        if way == want:
            u.found.append(("good", f"{me} is {role}, and {p.ref} pin {q.number}{self.named(q)} is an {want}."))
        elif way in {"input", "output"}:
            u.found.append(("bad", f"The code uses {me} as {role}, but {p.ref} pin {q.number}{self.named(q)} is an {way} too."))
        elif ends == {role}:
            u.found.append(("bad", f"The code uses {me} as {role}, and it meets {role} again at {p.ref} pin {q.number}{self.named(q)}. TX and RX must cross."))
        elif len(ends) == 1:
            u.found.append(("good", f"{me} is {role} and meets {min(ends)} at {p.ref} pin {q.number}."))

    def is_controller(self, p: Part) -> bool:
        return family_of(self.c, p) is not None

    # Two names on one pin.

    def contrary(self) -> None:
        for u in self.used:
            if len(u.roles) > 1:
                u.found.append(("bad", f"The code uses {self.call(u)} as {' and as '.join(sorted(u.roles))} at once."))
            elif u.roles - {"CS", "RTS", "CTS"} and (
                other := [x for x in u.pin.uses if re.match(r"analogRead|digital(?:Read|Write)|analogWrite|tone$", x.what)]
            ):
                state = "bad" if other[0].what == "analogRead" else "open"
                u.found.append((state, f"The code uses {self.call(u)} as {u.pin.role} and also with {other[0].what} in line {other[0].line}."))
        same: dict[str, list[Used]] = defaultdict(list)
        for u in self.used:
            if u.at:
                same[u.at.number].append(u)
        for group in same.values():
            for i, a in enumerate(group):
                for b in group[i + 1 :]:
                    ways = {a.pin.direction, b.pin.direction}
                    clash = ways == {"input", "output"} or (a.roles and b.roles and not a.roles & b.roles)
                    clash = clash or (bool(a.roles) != bool(b.roles) and "both" in ways and len(ways - {"unknown"}) > 1)
                    if clash:
                        b.found.append(("bad", (f"{self.call(a)} and {self.call(b)} are the same pin of {self.part.ref}, and the code uses it in two ways: "
                                        f"{self.use(a)} and {self.use(b)}.")))  # fmt: skip
                    elif a.pin.name and b.pin.name and not meaning(a.pin.name)[0] & meaning(b.pin.name)[0]:
                        b.found.append(("open", f"{self.call(a)} and {self.call(b)} are the same pin of {self.part.ref}. Whether that is meant cannot be said."))

    def halves(self) -> None:
        """A bus of which the code uses only some of the lines that the board has."""
        roles = {r: u for u in self.used for r in u.roles if u.net}
        nets = {u.net for u in self.used}
        for group in _PAIRS:
            mine = {r: u for r, u in roles.items() if r in group}
            told: set[str] = set()
            for role, u in sorted(mine.items()):
                for p in {p.ref: p for p, _ in self.far(u.net) if self.c.kind(p) == "U" and not self.is_controller(p)}.values():
                    for q in p.pins:
                        net = self.c.net(p, q)
                        lost = self.far_roles(p, q) & group
                        if not net or not lost or net == u.net or lost == {role} & {'SDA', 'SCL', 'MOSI', 'MISO', 'SCK', 'CS'} or net in told:
                            continue
                        there = self.c.joined(net, NEAR) & self.nets
                        if there and not there & nets:
                            told |= {net}
                            self.say("open", f"The code uses {self.call(u)} as {role}, but never the net {min(there)} of the same part {p.ref} ({q.name}).")

    @staticmethod
    def use(u: Used) -> str:
        where = f" in {u.pin.file} line {u.pin.line}"
        return (u.pin.role or {"both": "both ways"}.get(u.pin.direction, u.pin.direction)) + where

    # Whether the net is the one that the code means.

    def said(self, net: str) -> tuple[set[str], set[str], set[str]]:
        """Words of the net's own name, words of what hangs on it, and marks such as numbers."""
        if net in self._said:
            return self._said[net]
        own, marks = meaning(net_text(net))
        near: set[str] = set()
        for p, far in self.c.neighbours(net, "R"):
            if self.supply(far):
                near |= meaning(net_text(far))[0]
                continue
            # A divider or an LED behind its resistor.
            more, count = meaning(net_text(far))
            own |= more
            marks |= count
            near |= {w for q, x in self.others(far) if q.ref != p.ref for w in self.about(q, x, far)}
        for p, q in self.others(net):
            near |= self.about(p, q, net)
            if not own and self.c.kind(p) == "U" and not self.is_controller(p):
                marks |= meaning(q.name)[1]
        self._said[net] = own, near, marks
        return self._said[net]

    def kind_words(self, p: Part) -> set[str]:
        """What a part is, from its value, its library and its reference."""
        library, _, name = (p.lib_id or "").rpartition(":")
        found = meaning(p.value)[0] | meaning(name)[0] | meaning(library)[0]
        letters = re.match(r"[A-Z]*", p.ref)[0]
        found |= {"K": {"RELAY"}, "BT": {"BATTERY"}, "M": {"MOTOR"}, "BZ": {"BUZZER"}, "LS": {"BUZZER"}, "SW": {"BUTTON"}}.get(letters, set())
        if self.is_led(p):
            found |= {"LED"}
        elif self.c.kind(p) == "D":
            found -= {"LED"}
        return found

    def about(self, p: Part, q: Pin, net: str) -> set[str]:
        kind = self.c.kind(p)
        if kind in {"R", "C", "L", "FB"}:
            return set()
        found: set[str] = set()
        if not q.name.startswith("Pin_"):
            found |= meaning(q.name)[0]
            if kind == "U":
                found |= self.far_roles(p, q) - {"TX", "RX"}
        if self.is_controller(p):
            return found
        found |= self.kind_words(p)
        if kind == "Q" and self.takes(p, q):
            for n in {self.c.net(p, x) for x in p.pins} - {None, net}:
                if not self.supply(n):
                    found |= meaning(net_text(n))[0]
                    for o, _ in self.c.on(n):
                        if o.ref != p.ref and self.c.kind(o) not in {"R", "C"}:
                            found |= self.kind_words(o)
        return found

    def wants(self, u: Used) -> tuple[set[str], set[str], set[str]]:
        name = u.pin.name if not re.fullmatch(r"[AD]\d+|P[A-K]\d+", u.pin.name.upper()) else ""
        words, marks = meaning(name)
        extra, more = meaning(u.pin.about)
        extra -= {"WIRE", "SPI", "SERIAL"} | {w for w in extra if len(w) < 2}
        return words | u.roles, extra - words, marks or (more if not words else set())

    def score(self, u: Used, net: str, leave: frozenset[str] = frozenset()) -> float:
        words, extra, marks = self.wants(u)
        own, near, count = self.said(net)
        words, extra = words - leave, extra - leave
        score = 3.0 * len(words & (own | near)) + 1.0 * len(extra & (own | near))
        if score and marks and count:
            score += 1.0 if marks & count else -1.0
        elif score and bool(marks) != bool(count):
            score -= 0.5
        if score and words and words == own:
            score += 0.5
        if score and self.same_name(u, net):
            score += 0.25
        return score

    @staticmethod
    def same_name(u: Used, net: str) -> bool:
        """LED on the net led, which says more than LED on the net ws2812b."""
        there = literal(net_text(net))
        # TX on the net TX can be the TX of the other part.
        return bool(there) and not there & {"TX", "RX", "TXD", "RXD"} and there in {literal(u.pin.name), frozenset(u.roles)}

    def proves(self, u: Used, net: str) -> bool:
        """The part at the other end of this net has the pin that the role of this one needs."""
        for p, q in self.far(net):
            if self.c.kind(p) != "U" or self.is_controller(p):
                continue
            said = self.far_roles(p, q)
            if u.roles & said & {"SDA", "SCL", "MOSI", "MISO", "SCK", "CS"}:
                return True
            way = self.c.direction(p, q)
            if said & {"TX", "RX"} and (("TX" in u.roles and (way == "input" or said == {"RX"})) or ("RX" in u.roles and (way == "output" or said == {"TX"}))):
                return True
        return False

    def belongs(self, u: Used) -> None:
        me, net = self.call(u), u.net
        good = any(s == "good" for s, _ in u.found)
        if u.found and not good:
            return
        rivals = [n for n in sorted(self.nets) if n != net]
        leave: frozenset[str] = frozenset()
        if good and self.proves(u, net):
            # Only a second bus of the same kind can be meant instead.
            rivals = [n for n in rivals if self.proves(u, n)]
            leave = frozenset({"TX", "RX"})
            if not rivals:
                return
        here = self.score(u, net, leave)
        rest = {n: self.score(u, n, leave) for n in rivals}
        best = max(rest.values(), default=0.0)
        first = [n for n, s in rest.items() if s == best]
        words, _, marks = self.wants(u)
        if best > here:
            own, near, _ = self.said(net)
            theirs, _, count = self.said(first[0])
            if len(first) == 1 and words and words == theirs and marks == count and not words & (own | near) and not good and not words & {"TX", "RX"}:
                u.found.append(("bad", f"The code uses {me} on the net {net}, but the net {first[0]} of {self.part.ref} has that name."))
            else:
                u.found.append(("open", f"{me} is on the net {net}, but {first[0]} fits its name better."))
        elif best == here and (here > 0 or good) and first:
            u.found.append(("open", f"{me} is on the net {net}, but {', '.join(first[:3])} fits its name just as well."))
        elif here > 0 and not good:
            u.found.append(("good", f"{me} is on {net}{self.hangs_text(net)}."))
        elif not good:
            why = "the code gives it no name" if not u.pin.name else "nothing on the board has that name"
            u.found.append(("open", f"{me} is on the net {net}{self.hangs_text(net)}. Whether that is meant cannot be said, because {why}."))

    def hangs_text(self, net: str) -> str:
        some = hangs(self.c, self.part, net)[:3]
        return f" with {', '.join(some)}" if some else ""

    def serial(self) -> None:
        if not self.program.serial:
            return
        table = self.map.table
        file, _, line = self.program.serial.rpartition(":")
        if table and table.key in {"standard", "mega"}:
            for role in ("RX", "TX"):
                for u in self.used:
                    if u.place.code == table.names[role] and u.pin.direction != "unknown" and not u.roles:
                        self.reasons.append(
                            Reason(state="bad", text=f"The code uses {self.call(u)}, but Serial uses the same pin as {role}.", pin=self.pin_text(u),
                                   net=u.net, refs=[self.part.ref], file=u.pin.file, line=u.pin.line)
                        )  # fmt: skip
                        u.state = "no"
        self.reasons.append(Reason(state="note", text="Serial is started without pins. Its usual pins or USB are not compared.", file=file, line=int(line or 0)))

    # The answer.

    def unused(self) -> list[str]:
        taken = {u.at.number for u in self.used if u.at} | {q.number for u in self.used for q in u.place.pins}
        nets = {u.net for u in self.used}
        out = []
        for pin in self.part.pins:
            net = self.c.net(self.part, pin)
            name = self.c.pin_name(self.part, pin)
            if pin.number in taken or net in nets or net not in self.nets or not self.map.codes(pin.name):
                continue
            if _SILENT.fullmatch(net_word(net) or "") or any(self.c.kind(p) == "X" for p, _ in self.others(net)):
                continue
            code = self.map.codes(pin.name)[0]
            out.append(f"{code} (pin {pin.number}{f', {name}' if name != code and len(name) < 20 else ''}): {net}{self.hangs_text(net)}")
        return out

    def result(self) -> Result:
        p = self.program
        for x in p.not_read:
            self.reasons.append(Reason(state="open", text=f"Not read: {x.text}, because {x.why}.", file=x.file, line=x.line))
        self.reasons += [Reason(state="note", text=n) for n in p.notes]
        if not p.pins:
            self.reasons.append(Reason(state="open", text="No pin was found in the code."))
        states = [r.state for r in self.reasons]
        state = "no" if "bad" in states else "unknown" if "open" in states else "yes"
        order = {"bad": 0, "open": 1, "good": 2, "note": 3}
        self.reasons.sort(key=lambda r: order[r.state])
        rows = []
        for u in self.used:
            kinds = {s for s, _ in u.found}
            own = u.state or ("no" if "bad" in kinds else "unknown" if "open" in kinds else "yes")
            why = next((t for want in ("bad", "open", "note", "good") for s, t in u.found if s == want), "")
            rows.append(
                Row(
                    name=u.pin.name, raw=u.pin.raw, code=u.place.code, number=u.at.number if u.at else "", net=u.net,
                    on=hangs(self.c, self.part, u.net) if u.net and not self.supply(u.net) else [], direction=u.pin.direction, role=u.pin.role,
                    file=u.pin.file, line=u.pin.line, state=own, why=why,
                )
            )  # fmt: skip
        how = list(dict.fromkeys(u.place.how for u in self.used if u.place.how))
        return Result(
            path=p.path, ref=self.part.ref, chip=self.part.value, state=state, headline=self.headline(state), table=" ".join(how), rows=rows,
            reasons=self.reasons, not_read=p.not_read, unused=self.unused(), not_compared=NOT_COMPARED,
        )  # fmt: skip

    def headline(self, state: str) -> str:
        if state != "yes":
            want = "bad" if state == "no" else "open"
            found = [r for r in self.reasons if r.state == want]
            more = len(found) - 1
            return found[0].text + (f" And {more} more." if more else "")
        n = len(self.program.pins)
        return f"{'The one pin' if n == 1 else f'The {n} pins'} that the code uses {'fits' if n == 1 else 'fit'} {self.part.ref}."


def without_chip(program: Program, c: Circuit, wanted: str | None) -> Result:
    found = [Chip(ref=p.ref, value=p.mpn or p.value) for p, _ in controllers(c)]
    if wanted:
        text = f"{wanted} is not a controller on this board."
    elif found:
        text = f"The board has {len(found)} controllers: {', '.join(x.ref for x in found)}. Say which one runs this code."
    else:
        text = "No controller with named pins was found on this board."
    return Result(
        path=program.path, state="unknown", headline=text, reasons=[Reason(state="open", text=text)], not_read=program.not_read,
        chips=found, programs=program.programs, not_compared=NOT_COMPARED,
    )  # fmt: skip


__all__ = ["Match", "boards", "controllers", "without_chip"]
