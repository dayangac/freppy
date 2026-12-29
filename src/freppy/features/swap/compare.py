from __future__ import annotations

import re
from collections.abc import Callable

from ...checks.kinds import has_prefix
from ...checks.packages import contradicts, from_footprint, from_part_number
from ...models import Design, Node, Part, PartFacts, Pin
from ..bringup.wiring import Wiring
from ..mate.compare import Bench, volts
from .facts import (
    KINDS_OF_C,
    Fact,
    Read,
    Traits,
    main_value,
    of_sheet,
    pieces,
    size_of,
    typed,
    usual_watts,
)
from .model import Ask, Pair, Reason, Result
from .parts import (
    PLAIN,
    _named,
    choose,
    code_of,
    drawn_kind,
    is_polar_cap,
    library_kind,
    old_traits,
    symbol_info,
    units_of,
)
from .pins import Meeting, by_job, by_number, either_way, is_supply, key_of, shown
from .words import CLEAR, NOT_COMPARED

SAME = 0.01
NEAR = 0.2
# A capacitor should stand this much more than the voltage on it.
ROOM = 1.5
WORD = {"R": "resistor", "C": "capacitor", "L": "inductor", "FB": "ferrite bead", "F": "fuse", "D": "diode", "Q": "transistor",
        "U": "chip", "J": "connector", "X": "crystal", "SW": "switch", "JP": "jumper"}  # fmt: skip
# What has to be shown before nothing is left open.
NEEDS = {
    "R": ["value", "tolerance", "power"], "C": ["value", "tolerance", "voltage", "kind", "ends"], "L": ["value", "current"],
    "FB": ["value", "current"], "F": ["value", "voltage", "type"], "X": ["value", "load"], "D": ["type", "ratings", "ends"],
    "Q": ["type", "voltage", "current", "drive"], "J": ["plug"], "U": ["job", "supply", "level", "current"],
}  # fmt: skip
_PUMP = re.compile(
    r"\b(?:SW|LX|PH|BST|BOOT\w*|VCP|CPUMP|CP[+\-NP]?|C\d?[+\-]|CAP\w*|HO|VB|V-)\b|C\d[+-]",
    re.IGNORECASE,
)
_SPECIAL = {
    "R": {"a heat sensor": r"thermistor|\bntc|\bptc", "a light sensor": r"\bldr|photo", "a surge limiter": r"varistor|\bvdr|\bmov\b",
          "a potentiometer": r"potentiometer|trimmer|trimpot", "a fusible resistor": r"fusible"},
    "C": {"a mains safety capacitor": r"\b[XY][12]\b", "an adjustable capacitor": r"trimmer|variable", "a feedthrough capacitor": r"feedth"},
    "L": {"a filter with two windings": r"common.?mode|\bcmc\b|coupled|transformer"},
}  # fmt: skip
_CALM = {"R", "C", "U", "X", "TP"}


def amps(value: float) -> str:
    return f"{value:.3g} A" if value >= 1 else f"{value * 1000:.3g} mA"


def watts(value: float) -> str:
    return f"{value:.3g} W" if value >= 1 else f"{value * 1000:.3g} mW"


def near(a: float, b: float, share: float = SAME) -> bool:
    return abs(a - b) <= share * max(abs(a), abs(b))


def swapped(design: Design, part: Part) -> Design:
    """The circuit with this part in the place of the one with the same name."""
    pins = {p.number: p.net for p in part.pins}
    nets = []
    for net in design.nets:
        mine = [Node(ref=part.ref, pin=n) for n, name in pins.items() if name == net.name]
        if not mine and not any(x.ref == part.ref for x in net.nodes):
            nets.append(net)
            continue
        nodes = [x for x in net.nodes if x.ref != part.ref]
        nets.append(net.model_copy(update={"nodes": [*nodes, *mine]}))
    parts = [part if p.ref == part.ref else p for p in design.parts]
    return design.model_copy(update={"parts": parts, "nets": nets})


class Swap:
    """One part of the board held against the one that a person has instead."""

    def __init__(
        self, design: Design, facts: dict[str, PartFacts], ask: Ask, sheet: PartFacts | None = None
    ) -> None:
        self.design, self.facts, self.ask = design, facts, ask
        self.b = Bench(design, facts)
        self.c, self.w = self.b.c, self.b.w
        old = next((p for p in self.c.all_parts if p.ref == ask.ref), None)
        if old is None:
            raise ValueError(f"there is no part {ask.ref} on this board")
        if old.dnp:
            raise ValueError(f"{ask.ref} is marked as not fitted")
        if not old.pins:
            raise ValueError(f"{ask.ref} has no pins")
        self.old, self.kind = old, self.c.kind(old)
        self.new = choose(old, self.kind, ask)
        self.reasons: list[Reason] = []
        self.shown: set[str] = set()
        self.had: Traits = old_traits(old, self.kind, facts.get(old.ref), ask)
        self.has: Traits = self.new.traits
        self.nets = {p.number: self.c.net(old, p) for p in old.pins}
        self.same_code = self._same_code()
        self.same_name = self.new.value.strip().lower() == old.value.strip().lower()
        self.same_foot = self.new.footprint == old.footprint
        if (
            self.same_foot
            and self.same_name
            and not ask.pins
            and not ask.facts
            and self.new.symbol in {None, old.lib_id}
        ):
            raise ValueError("this is the same part in the same package")
        self.meet = self._meeting()
        self.part = self._part()
        self.after = swapped(design, self.part)
        self.has, self.had = Read(of_sheet(sheet) | self.has), Read(self.had)
        self._judge()
        self._unread()

    def _unread(self) -> None:
        """What a person states and no rule looks at must not vanish."""
        for text, traits, whose in (
            (self.ask.facts, self.has, "the new part"),
            (self.ask.old_facts, self.had, "the old part"),
        ):
            for piece in pieces(text):
                if not set(typed(piece)) & traits.used:
                    self.say("open", f"You state {piece} for {whose}. That is not compared here.")

    def _same_code(self) -> bool:
        """Whether both carry one order code. A symbol of another part takes that back."""
        code, symbol = code_of(self.new.value), self.new.symbol
        if not code or code not in {code_of(self.old.value), code_of(self.old.mpn)}:
            return False
        name = code_of((symbol or "").partition(":")[2])
        return symbol in {None, self.old.lib_id} or name.startswith(code)

    # Words

    def say(
        self,
        state: str,
        text: str,
        topic: str = "",
        pin: str = "",
        net: str | None = None,
        ask: str = "",
        refs: list[str] | None = None,
        ask_old: bool = False,
    ) -> None:
        if topic:
            self.shown.add(topic)
        if not any(r.text == text for r in self.reasons):
            self.reasons.append(
                Reason(
                    state=state,
                    text=text,
                    pin=pin,
                    net=net,
                    ask=ask,
                    ask_old=ask_old,
                    refs=refs or [],
                )
            )  # type: ignore[arg-type]

    # Pins

    def _meeting(self) -> Meeting:
        # An unconnected pin keeps its place, but not the name that KiCad gives to its loose end.
        old = [p.model_copy(update={"net": self.nets[p.number]}) for p in self.old.pins]
        new, k = self.new, self.kind
        used = {
            n
            for n in self.nets.values()
            if n and any(p.ref != self.old.ref for p, _ in self.c.on_with_dnp(n))
        }
        real = [p for p in new.pins if p.etype != "free"]
        polar = k == "C" and (
            new.polar or is_polar_cap(self.old.lib_id, self.old.footprint, self.old.value)
        )
        if len(old) == len(real) == 2 and (k in PLAIN or k == "X") and not polar:
            return self._free(either_way(old, real))
        if polar and len(old) == len(real) == 2:
            return self._free(self._poles(old, real))
        plain = self.same_foot and not self.ask.pins and not new.symbol
        if k == "J" or (self.same_code and plain):
            return self._free(by_number(old, real, "the same pin number"))
        units = None
        if self.new.symbol and (mine := self._own_symbol()):
            units = units_of(mine), units_of(self.new.symbol)
        return self._free(by_job(old, real, used, units, twins=k == "X"))

    def _own_symbol(self) -> str | None:
        if symbol_info(self.old.lib_id) is not None:
            return self.old.lib_id
        return _named(self.old.value, self.old.footprint)

    def _free(self, found: Meeting) -> Meeting:
        for pin in self.new.pins:
            if pin.etype == "free":
                found.nets[pin.number], found.why[pin.number] = (
                    None,
                    "holds the part, joins nothing",
                )
        return found

    def _poles(self, old: list[Pin], new: list[Pin]) -> Meeting:
        """A capacitor with a plus side: it has to go to the higher net."""
        if not self.new.polar:
            return either_way(old, new)
        found = Meeting()
        plus = next((p for p in new if p.name == "+"), None)
        minus = next((p for p in new if p is not plus), new[-1])
        level = {p.number: self.level(p.net) for p in old}
        was = is_polar_cap(self.old.lib_id, self.old.footprint, self.old.value)
        high = next((p for p in old if p.name == "+"), None) or (
            next((p for p in old if p.number == "1"), None) if was else None
        )
        values = [level[p.number] for p in old]
        known = None not in values and values[0] != values[1]
        if known:
            top = max(old, key=lambda p: level[p.number])  # type: ignore[arg-type,return-value]
            if high and top is not high:
                found.faults.append(
                    (
                        plus.number if plus else "",
                        f"The plus side of {self.old.ref} is on {high.net}, which is the lower net.",
                        True,
                        high.net,
                    )
                )
            high = top
        if plus is None or high is None:
            text = (
                "It has a plus side, and nothing says which pad that is."
                if plus is None
                else "It has a plus side, and nothing says which net is the higher one."
            )
            for a, b in zip(old, new, strict=True):
                found.nets[b.number], found.old[b.number] = a.net, a
                found.faults.append((b.number, text, False, a.net))
            found.whole = False
            return found
        low = next(p for p in old if p is not high)
        for pin, twin, side in ((plus, high, "plus"), (minus, low, "minus")):
            found.nets[pin.number], found.old[pin.number] = twin.net, twin
            how = "the higher net" if known else "as the old one"
            found.why[pin.number] = f"{side} side, {how if side == 'plus' else 'the other net'}"
        return found

    def _part(self) -> Part:
        new, old = self.new, self.old
        keep = {p.number: p.net for p in old.pins if self.c.net(old, p) is None}
        pins = [
            Pin(number=p.number, name=p.name, etype="passive" if p.etype == "free" else p.etype,
                net=self.meet.nets.get(p.number) or (keep.get(p.number) if self.same_foot else None))
            for p in new.pins
        ]  # fmt: skip
        kept = (
            self.same_name
            or self.kind in PLAIN | {"J", "X"}
            or (old.lib_id or "").startswith("Device:")
        )
        return old.model_copy(update={
            "value": new.value, "footprint": new.footprint, "lib_id": new.symbol or (old.lib_id if kept else None),
            "mpn": None, "datasheet": new.datasheet or None, "pins": pins, "fields": {},
            "joined": old.joined if self.same_foot else [],
        })  # fmt: skip

    # Voltages

    def level(self, net: str | None) -> float | None:
        if not net:
            return None
        if self.w.low(net):
            return 0.0
        return self.b.level(net) if self.w.rail(net) else None

    def by_name(self, net: str | None) -> None:
        """Say so when only a name tells the voltage of a net."""
        if (
            net
            and not self.w.low(net)
            and not any(x.read for x in self.b.sources(net, self.old.ref))
        ):
            self.say(
                "note",
                f"Only the name of {net} says that it has {volts(self.level(net) or 0)}.",
                net=net,
            )

    def _calm(self, net: str) -> bool:
        """Whether nothing on this net can lift it above the supplies."""
        for part, _ in self.c.on(net):
            if part.ref == self.old.ref:
                continue
            far = [self.c.net(part, p) for p in part.pins]
            if self.c.kind(part) == "D" and all(n == net or self.level(n) is not None for n in far):
                # A diode to a supply brings no higher voltage than that supply.
                continue
            if (
                self.c.kind(part) not in _CALM
                or part.lib_id
                and re.search(r"Potentiometer", part.lib_id)
            ):
                return False
            if self.c.kind(part) == "U" and any(_PUMP.search(p.name) for p in part.pins):
                return False
        return True

    def across(self) -> tuple[float, bool] | None:
        """The voltage between the two pins; the second value is False if it is only the most it can be."""
        nets = [n for n in dict.fromkeys(self.nets.values()) if n]
        if len(nets) != 2:
            return None
        a, b = (self.level(n) for n in nets)
        if a is not None and b is not None:
            for net in nets:
                self.by_name(net)
            return abs(a - b), True
        rails = [self.b.level(r.net) for r in self.w.rails]
        if (
            not rails
            or None in rails
            or not all(self.level(n) is not None or self._calm(n) for n in nets)
        ):
            return None
        span = max(0.0, *rails) - min(0.0, *rails)  # type: ignore[type-var,operator]
        # Behind a capacitor a net can swing to both sides of a supply.
        return span * (1 if a is not None or b is not None else 2), False

    # The answer

    def _judge(self) -> None:
        new, kind = self.new, self.kind
        if new.kind != kind and not (kind == "?" or new.kind == "?"):
            self.say(
                "bad",
                f"{self.old.ref} is a {WORD.get(kind, kind)}, but {new.value} is a {WORD.get(new.kind, new.kind)}.",
                "value",
            )
        self._package()
        for pin, text, settled, net in self.meet.faults:
            self.say("bad" if settled else "open", text, pin=pin, net=net)
        for pin, text in self.meet.notes:
            self.say("open", text, pin=pin)
        for text in self.meet.said:
            self.say("note", text)
        self._special()
        rule = {
            "R": self._resistor, "C": self._capacitor, "L": self._coil, "FB": self._coil, "F": self._fuse, "X": self._crystal,
            "D": self._diode, "Q": self._transistor, "J": self._plug, "U": self._chip,
        }.get(kind)  # fmt: skip
        if rule is None or has_prefix(self.old.ref, "RV", "TH", "RT", "K", "LS", "BZ", "MK"):
            self.say(
                "open",
                f"freppy has no rule for a part like {self.old.ref}, so nothing shows that the new one does the same.",
            )
        else:
            rule()
            for topic in NEEDS[kind]:
                if topic not in self.shown:
                    self.say("open", f"Nothing shows that the {topic} of the new part is right.")

    def _special(self) -> None:
        """Parts that are more than their value, such as a resistor that measures heat."""
        old, new = (
            {word for word, pattern in _SPECIAL.get(self.kind, {}).items() if re.search(pattern, text, re.IGNORECASE)}
            for text in (f"{self.old.lib_id} {self.old.value} {self.old.footprint}", f"{self.new.symbol} {self.new.value} {self.new.footprint}")
        )  # fmt: skip
        if old != new:
            self.say("bad", f"Only one of the two is {min(old ^ new)}.")
        elif old:
            self.say("open", f"Both are {min(old)}. Whether they behave the same is not known.")

    def _package(self) -> None:
        new = self.new
        drawn = drawn_kind(new.footprint)
        if self.same_foot and not self.ask.footprint and not new.symbol:
            name = (new.footprint or "").rpartition(":")[2]
            sure = self.kind != "J" or self.same_name
            text = f"The footprint of {new.value} is not stated. It is taken to be {name}."
            self.say("note" if sure else "open", text)
        elif self.same_foot:
            self.say("good", "The same pads as before.")
        elif (
            drawn
            and drawn != self.kind
            and not (self.kind == "FB" and drawn == "L")
            and self.kind in PLAIN | {"D", "X"}
        ):
            self.say(
                "bad" if {drawn, self.kind} != {"L", "FB"} else "note",
                f"{new.footprint} is drawn for a {WORD.get(drawn, drawn)}.",
            )
        elif (new.footprint or "").startswith("project:"):
            self.say(
                "note",
                "The pads come from your own part file. Compare them with the part in your hand.",
            )
            for text in (new.shape.warnings if new.shape else [])[:3]:
                self.say("open", f"The part file says: {text[:200]}")
        elif drawn is None and self.kind in PLAIN:
            self.say(
                "open", f"Nothing says that {new.footprint} is the package of a {WORD[self.kind]}."
            )
        if new.doubt:
            self.say("open", new.doubt)
        elif not new.numbered and self.kind not in PLAIN | {"J"}:
            self.say(
                "open",
                "Nothing shows which pin has which number on the new part. Choose its symbol, or type its pins.",
            )
        made = from_part_number(new.value) if self.kind == "U" else None
        foot = from_footprint(new.footprint)
        if made and foot and contradicts(made, foot):
            self.say(
                "bad",
                f"The order code {new.value} is for {made.family}, but the pads are for {foot.family}.",
            )

    def _need(
        self,
        topic: str,
        key: str,
        what: str,
        unit: Callable[[float], str],
        ask: str,
        enough: float | None = None,
        why: str = "",
    ) -> bool | None:
        """The new part has to stand at least what the old one did, or what is known to be needed."""
        has, had = self.has.get(key), self.had.get(key)
        if has is None:
            self.say("open", f"The {what} of the new part is not stated.", topic, ask=ask)
            return None
        if had is not None and has.number >= had.number * (1 - SAME):
            self.say(
                "good",
                f"It stands {unit(has.number)} ({has.said}), the old one {unit(had.number)} ({had.said}).",
                topic,
            )
            return True
        if enough is not None and has.number >= enough:
            self.say("good", f"It stands {unit(has.number)} ({has.said}). {why}", topic)
            return True
        if had is not None:
            text = f"It stands {unit(has.number)} ({has.said}), but the old one {unit(had.number)} ({had.said})."
            self.say("open", f"{text} Whether less is enough here is not known.", topic)
            return False
        self.say(
            "open",
            f"It stands {unit(has.number)} ({has.said}). What the old one stands is not known.",
            topic,
            ask=ask,
            ask_old=True,
        )
        return None

    def _value(self, unit: str) -> None:
        old, new = self.had.get("main"), self.has.get("main")
        if old is None:
            self.say("open", f"The board does not say the value of {self.old.ref}.", "value")
        elif new is None:
            other = next(
                (
                    k
                    for k in ("R", "C", "L", "X")
                    if k != self.kind and main_value(k, self.new.value) is not None
                ),
                None,
            )
            wrong = (
                other
                and not (other == "R" and self.kind in {"FB", "F"})
                and re.search(r"[FHz\u03a9]$|[pnuµ]\d*$", self.new.value.split()[0])
            )
            self.say(
                "bad" if wrong else "open",
                f"{self.new.value!r} is no value of a {WORD[self.kind]}.",
                "value",
            )
        elif near(old.number, new.number):
            self.say("good", f"The value is the same, {self.new.value.split()[0]}.", "value")
        else:
            close = near(old.number, new.number, NEAR)
            text = f"The value is another one: {self.new.value.split()[0]} for {self.old.value.split()[0]}{unit}."
            self.say(
                "open" if close else "bad",
                f"{text} Whether the circuit stands that is not known." if close else text,
                "value",
            )

    def _tolerance(self) -> None:
        old, new = self.had.get("tolerance"), self.has.get("tolerance")
        if new and old:
            fine = new.number <= old.number
            self.say(
                "good" if fine else "bad",
                f"The tolerance is {new.number:g} %, the old one had {old.number:g} %.",
                "tolerance",
            )
        elif old:
            self.say(
                "open",
                f"The old one has {old.number:g} %. The tolerance of the new one is not stated.",
                "tolerance",
                ask=f"{old.number:g}%",
            )
        elif self.old.mpn:
            self.say(
                "open",
                f"The board asks for {self.old.mpn}. Its tolerance is not stated here.",
                "tolerance",
                ask="1%",
                ask_old=True,
            )
        elif new and new.number > 1 and self.kind == "R":
            self.say(
                "open",
                f"The tolerance is {new.number:g} %. What the circuit needs is not stated.",
                "tolerance",
                ask=f"{new.number:g}%",
                ask_old=True,
            )
        else:
            self.say(
                "note",
                "The tolerance the circuit needs is not stated, so it is not compared.",
                "tolerance",
            )

    def _resistor(self) -> None:
        self._value("")
        self._tolerance()
        ohm = self.has.get("main")
        rating = self.has.get("watts") or usual_watts(self.new.footprint)
        was = self.had.get("watts") or usual_watts(self.old.footprint)
        found = self.across()
        least = found[0] ** 2 / ohm.number if found and ohm and ohm.number > 1 else None
        if found and found[0] > 50:
            self.say(
                "open",
                f"Up to {volts(found[0])} lie across it. Which voltage it stands is not known.",
            )
        if rating is None:
            if least is not None and least <= 0.02:
                self.say("good", f"It turns at most {watts(least)} into heat.", "power")
            else:
                self.say("open", "The power it stands is not stated.", "power", ask="0.25W")
            return
        if least is not None and found and found[1] and least > rating.number:
            self.say(
                "bad",
                f"It turns {watts(least)} into heat, but stands {watts(rating.number)} ({rating.said}).",
                "power",
            )
        elif least is not None and least <= rating.number / 2:
            self.say(
                "good",
                f"It turns at most {watts(least)} into heat and stands {watts(rating.number)} ({rating.said}).",
                "power",
            )
        elif was and rating.number >= was.number:
            self.say(
                "good",
                f"It stands {watts(rating.number)} ({rating.said}), the old one {watts(was.number)} ({was.said}).",
                "power",
            )
        elif was:
            self.say(
                "open",
                f"It stands {watts(rating.number)} ({rating.said}), the old one {watts(was.number)} ({was.said}). How much it turns into heat is not known.",
                "power",
            )
        else:
            self.say(
                "open", "Neither the heat in it nor what the old one stands is known.", "power"
            )

    def _capacitor(self) -> None:
        self._value("")
        self._tolerance()
        self._cap_voltage()
        self._cap_kind()
        polar = self.new.polar
        if not self.meet.faults:
            said = (
                "Its plus side is on the higher net."
                if polar
                else "It has no plus side, so both ways are right."
            )
            self.say("good", said, "ends")
        self.shown.add("ends")
        old, new = self._sort(False), self._sort(True)
        if old != new:
            made = next((f.ref for f in self.w.feeds if f.net in self.nets.values()), None)
            text = f"The old one is {old}, the new one {new}."
            if made:
                more = f"{made} may need the other kind on this net."
                self.say("open", f"{text} {more}", refs=[made])
            elif new == "not polarised":
                more = "A ceramic one can lose much of its value under voltage."
                self.say("open", f"{text} {more}")
            else:
                fine = old != "not polarised"
                self.say("note" if fine else "open", f"{text} Its inner resistance is another one.")
        elif new == "not polarised":
            self._shrunk()

    def _shrunk(self) -> None:
        """A large value in a smaller ceramic case keeps less of it under voltage."""
        sizes = [size_of(p.footprint) for p in (self.old, self.part)]
        farad, rated = self.has.get("main"), self.has.get("volts")
        if None in sizes or not farad or farad.number < 1e-6 or sizes[1] >= sizes[0]:  # type: ignore[operator]
            return
        found = self.across()
        if found is None or rated is None or found[0] > rated.number / 4:
            self.say(
                "open",
                f"In {sizes[1]} it can lose more of its value under voltage than in {sizes[0]}.",
            )

    def _sort(self, new: bool) -> str:
        """What a capacitor is built like, as far as its names say."""
        part = self.part if new else self.old
        text = f"{part.value} {part.footprint}".lower()
        if "tantal" in text:
            return "tantalum"
        if re.search(r"cp_elec|cp_radial|cp_axial|electrolyt|elko", text):
            return "electrolytic"
        polar = self.new.polar if new else is_polar_cap(part.lib_id, part.footprint, part.value)
        return "polarised" if polar else "not polarised"

    def _cap_voltage(self) -> None:
        has, had, found = self.has.get("volts"), self.had.get("volts"), self.across()
        need = found[0] if found else None
        if has is None:
            say = (
                f"{volts(need)} lie across it"
                if found and found[1]
                else "The voltage across it is not known"
            )
            ask = f"{max(16, round((need or 0) * 2)):g}V"
            self.say(
                "open",
                f"Which voltage the new one stands is not stated. {say}.",
                "voltage",
                ask=ask,
            )
        elif found and found[1] and has.number < need:  # type: ignore[operator]
            self.say(
                "bad",
                f"It stands {volts(has.number)} ({has.said}), but {volts(need or 0)} lie across it.",
                "voltage",
            )
        elif (
            self._sort(True) == "tantalum"
            and (need is None or has.number < need * 2)
            and not (had and self._sort(False) == "tantalum" and has.number >= had.number)
        ):
            self.say(
                "open",
                f"It stands {volts(has.number)}. Tantalum should stand twice the voltage across it, "
                f"which is {'not known' if need is None else volts(need)}.",
                "voltage",
                ask="25V",
            )
        elif had and has.number >= had.number:
            self.say(
                "good",
                f"It stands {volts(has.number)} ({has.said}), the old one {volts(had.number)}.",
                "voltage",
            )
        elif need is not None and has.number >= need * ROOM:
            most = "" if found and found[1] else "at most "
            self.say(
                "good",
                f"It stands {volts(has.number)} ({has.said}). {most.capitalize()}{volts(need)} lie across it.",
                "voltage",
            )
        elif need is not None and found and found[1]:
            self.say(
                "open",
                f"It stands {volts(has.number)}, and {volts(need)} lie across it. That leaves little room.",
                "voltage",
            )
        else:
            self.say(
                "open",
                f"It stands {volts(has.number)}. Neither the voltage across it nor what the old one stands is known.",
                "voltage",
                ask="16V",
                ask_old=True,
            )

    def _cap_kind(self) -> None:
        has, had = self.has.get("dielectric"), self.had.get("dielectric")
        farad = self.had.get("main")
        # Between a supply and ground the value hardly matters; in a filter it does.
        supply = all(self.level(n) is not None for n in self.nets.values() if n)
        most = 1e-9 if supply else 47e-9
        if had and has:
            worse = (
                KINDS_OF_C.index(str(has.value)) - KINDS_OF_C.index(str(had.value))
                if {has.value, had.value} <= set(KINDS_OF_C)
                else 0
            )
            if worse > 0:
                hard = had.value == "C0G" or has.value in {"Y5V", "Z5U"}
                self.say(
                    "bad" if hard else "open",
                    f"It is {has.value}, which holds its value worse than {had.value}.",
                    "kind",
                )
            else:
                self.say("good", f"It is {has.value}, the old one {had.value}.", "kind")
        elif had:
            self.say(
                "open",
                f"The old one is {had.value}. What the new one is made of is not stated.",
                "kind",
                ask=str(had.value),
            )
        elif has and has.value in {"Y5V", "Z5U"}:
            self.say(
                "open",
                f"It is {has.value}, which loses most of its value with heat and voltage.",
                "kind",
            )
        elif self.old.mpn:
            self.say(
                "open",
                f"The board asks for {self.old.mpn}. What it is made of is not stated here.",
                "kind",
                ask="X7R",
                ask_old=True,
            )
        elif farad and farad.number <= most * (1 + SAME) and not (has and has.value == "C0G"):
            self.say(
                "open",
                "Small capacitors often have to be C0G. What this one is made of is not stated.",
                "kind",
                ask="C0G",
            )
        else:
            self.say(
                "note", "What the old one is made of is not stated, so it is not compared.", "kind"
            )

    def _coil(self) -> None:
        self._value("")
        self._need("current", "amps", "current", amps, "2A")
        self.say("note", "The resistance of its wire is not compared.")

    def _fuse(self) -> None:
        self._value("")
        old, new = ("resettable" if re.search(r"poly|resett|ptc", f"{lib} {value} {foot}", re.IGNORECASE) else "fuse"
                    for lib, value, foot in ((self.old.lib_id, self.old.value, self.old.footprint), (self.new.symbol, self.new.value, self.new.footprint)))  # fmt: skip
        if old != new:
            self.say("bad", "One of the two is a resettable fuse and the other is not.", "type")
        else:
            self.say("open", "Whether both are slow or fast is not stated.", "type")
        found = self.across()
        self._need(
            "voltage", "volts", "voltage", volts, "32V", None if found is None else found[0] * ROOM
        )

    def _crystal(self) -> None:
        self._value("")
        kinds = [
            bool(re.search(r"resonator|ceramic", f"{a} {b}", re.IGNORECASE))
            for a, b in ((self.old.lib_id, self.old.value), (self.new.symbol, self.new.value))
        ]
        if kinds[0] != kinds[1]:
            self.say("bad", "One of the two is a crystal and the other a resonator.", "load")
            return
        has, had = self.has.get("load"), self.had.get("load")
        if has and had:
            fine = near(has.number, had.number, 0.03)
            self.say(
                "good" if fine else "bad",
                f"Its load is {has.number:g} pF, the old one had {had.number:g} pF.",
                "load",
            )
        else:
            whose = "new one" if had else "old one" if has else "two"
            self.say(
                "open",
                f"The load capacitance of the {whose} is not stated.",
                "load",
                ask="load 18pF",
            )
        self.say(
            "note", "How exact its frequency is and how hard it may be driven are not compared."
        )

    def _type(self, what: str = "type") -> str | None:
        """The same kind of part, by the words of the library or because it is the same order code."""
        if self.same_code:
            self.say("good", "It has the same order code.", what)
            # What a person states about it still counts, also against the code.
            if not self.ask.facts:
                return "same"
        old, new = (
            self._word(t, p)
            for t, p in (
                (self.had, (self.old.lib_id, self.old.value)),
                (self.has, (self.new.symbol, self.new.value)),
            )
        )
        if self.same_code:
            return new
        if old is None or new is None:
            whose = (
                "either"
                if old is None and new is None
                else "the old one"
                if old is None
                else "the new one"
            )
            self.say("open", f"What kind of {WORD[self.kind]} {whose} is, is not known.", what)
            return None
        if old != new:
            harmless = {old, new} <= {"schottky", "switching", "rectifier"} and new != "rectifier"
            self.say(
                "open" if harmless else "bad", f"The old one is {old}, the new one {new}.", what
            )
            return None
        self.say("good", f"Both are {new}.", what)
        return new

    def _word(self, traits: Traits, names_: tuple[str | None, str]) -> str | None:
        text = f"{names_[0] or ''} {names_[1]}"
        if (known := traits.get("type")) is not None:
            return str(known.value)
        source = names_[0] or ""
        if self.kind in {"D", "Q"} and symbol_info(source) and (word := library_kind(source)):
            return word
        if self.kind != "D":
            return None
        for word, pattern in (
            ("LED", r"\bLED\b|:LED"),
            ("tvs", r"TVS|ESD"),
            ("zener", r"zener"),
            ("schottky", r"schottky"),
        ):
            if re.search(pattern, text, re.IGNORECASE):
                return word
        both = f"{self.old.footprint if names_[1] == self.old.value else self.new.footprint}"
        return "LED" if re.search(r"LED_", both) else None

    def _diode(self) -> None:
        word = self._type()
        if not self.meet.faults:
            self.say("good", "Both ends are where they were.", "ends")
        self.shown.add("ends")
        if len(self.new.pins) != 2 and not self.same_code:
            self.say(
                "open", "It has more than one diode in it, or pins that a diode does not have."
            )
        if word == "same":
            self.shown.add("ratings")
        elif word == "LED":
            self._led()
        elif word in {"zener", "tvs"}:
            old, new = self.had.get("volts"), self.has.get("volts")
            if old and new:
                fine = near(old.number, new.number, 0.02)
                self.say(
                    "good" if fine else "bad",
                    f"It limits at {volts(new.number)}, the old one at {volts(old.number)}.",
                    "ratings",
                )
            else:
                self.say(
                    "open",
                    "The voltage at which it limits is not stated for both.",
                    "ratings",
                    ask="5.1V",
                )
            if word == "tvs":
                self.say("open", "How much it takes and how it loads the signal are not known.")
            else:
                self._need("ratings", "watts", "power", watts, "0.5W")
        elif word:
            self._need("ratings", "volts", "voltage", volts, "40V")
            self._need("ratings", "amps", "current", amps, "1A")
            self.say("note", "How much voltage it takes away and how fast it is are not compared.")

    def _led(self) -> None:
        old, new = self.had.get("colour"), self.has.get("colour")
        if old and new:
            fine = old.value == new.value
            more = (
                ""
                if fine
                else " It needs another voltage, so it may stay dark or get too much current."
            )
            self.say(
                "good" if fine else "open",
                f"It is {new.value}, the old one {old.value}.{more}",
                "ratings",
            )
        elif old or new:
            shade = str((old or new).value)  # type: ignore[union-attr]
            self.say(
                "open",
                f"The {'old' if old else 'new'} one is {shade}. The colour of the other is not stated.",
                "ratings",
                ask=shade if old else "",
            )
        elif self.same_name:
            self.say(
                "note",
                "The board does not say the colour. Another colour needs another resistor.",
                "ratings",
            )
        else:
            self.say(
                "open",
                "The colour is not stated, and it decides how much voltage it needs.",
                "ratings",
                ask="red",
            )
        has = self.has.get("amps")
        if has:
            top = max((x for r in self.w.rails if (x := self.b.level(r.net))), default=None)
            legs = [p for n in self.nets.values() if n for p, _ in self.c.neighbours(n, "R")]
            ohm = main_value("R", legs[0].value) if len(legs) == 1 else None
            if top and ohm and top / ohm <= has.number:
                self.say(
                    "good",
                    f"At most {amps(top / ohm)} flow through {legs[0].ref}. It stands {amps(has.number)}.",
                )
            else:
                self.say("open", f"It stands {amps(has.number)}. Whether more flows is not known.")
        else:
            self.say("note", "The current it stands is not stated. Most need less than 20 mA.")

    def _transistor(self) -> None:
        word = self._type()
        if word == "same":
            self.shown |= {"voltage", "current", "drive"}
            self._heat()
            return
        self._need("voltage", "volts", "voltage", volts, "60V")
        self._need("current", "amps", "current", amps, "0.5A")
        self._heat()
        if word and "channel" in word:
            self._gate()
        elif word:
            old, new = self.had.get("gain"), self.has.get("gain")
            if old and new and new.number >= old.number:
                self.say(
                    "good", f"Its gain is {new.number:g}, the old one had {old.number:g}.", "drive"
                )
            else:
                self.say(
                    "open",
                    "Whether its gain is enough is not known. State it for both.",
                    "drive",
                    ask="gain 100",
                )

    def _gate(self) -> None:
        has = self.has.get("gate")
        gate = next((p for p in self.old.pins if key_of(p) == "G"), None)
        net = self.nets.get(gate.number) if gate else None
        if has is None:
            self.say(
                "open",
                "At which gate voltage it is fully on is not stated.",
                "drive",
                ask="gate 2.5V",
            )
            return
        chips = [x for x in self.b.chips(net) if x[0].ref != self.old.ref] if net else []
        levels = [self.b.chip_levels(p)[0] for p, _ in chips]
        if (
            len(levels) == 1
            and levels[0]
            and not any(
                self.w.low(far)
                for _, far in self.c.neighbours(net or "", "R")
                if self.c.is_short(_, 1.0)
            )
        ):
            low = min(levels[0])
            source = next((self.nets[p.number] for p in self.old.pins if key_of(p) == "S"), None)
            if any(p.name.strip() in {"+", "-"} or "open" in p.etype for p in chips[0][0].pins):
                self.say(
                    "open",
                    f"How high {chips[0][0].ref} lifts the gate is not known. It may stay below its supply.",
                    "drive",
                )
            elif not self.w.low(source):
                self.say(
                    "open", f"Its source is on {source}, so the gate voltage is not known.", "drive"
                )
            elif low >= has.number:
                self.say(
                    "good",
                    f"{chips[0][0].ref} drives the gate with {volts(low)}. It is on at {volts(has.number)}.",
                    "drive",
                )
            else:
                self.say(
                    "bad",
                    f"{chips[0][0].ref} drives the gate with {volts(low)}, but it needs {volts(has.number)}.",
                    "drive",
                )
        else:
            self.say("open", "Which voltage drives the gate is not known.", "drive")

    def _heat(self) -> None:
        if not self.same_foot:
            self.say(
                "open",
                "In another package it gets rid of less or more heat. How hot it gets is not known.",
            )

    def _plug(self) -> None:
        names = {p.number: key_of(p) for p in self.old.pins}
        other = [p.number for p in self.new.pins if key_of(p) and key_of(p) != names.get(p.number)]
        if other:
            self.say(
                "open",
                f"The names of pin {', '.join(other[:6])} differ from the old ones. A connector is joined by number.",
                "plug",
            )
        old, new = (self._family(f) for f in (self.old.footprint, self.new.footprint))
        if self.same_foot:
            self.say("good", "The same connector pads, so the same plug.", "plug")
        elif old is None or new is None:
            self.say(
                "open",
                "Whether the same plug goes in cannot be told from the names of the footprints.",
                "plug",
            )
        elif old != new:
            what = f"{old[0]} {old[1]}, pitch {old[2]} mm", f"{new[0]} {new[1]}, pitch {new[2]} mm"
            self.say(
                "bad",
                f"Another plug goes in: the old one is {what[0]}, the new one {what[1]}.",
                "plug",
            )
        else:
            self.say("good", f"Both are {new[0]} {new[1]} with a pitch of {new[2]} mm.", "plug")
            self.say("note", "Look whether the plug still comes in from the right side.")
        if not self.same_foot:
            self.say("note", "The current it stands is not compared.")

    @staticmethod
    def _family(footprint: str | None) -> tuple[str, str, str] | None:
        name = (footprint or "").rpartition(":")[2]
        head, count, pitch = (
            re.search(p, name)
            for p in (r"^([A-Za-z]+(?:_[A-Za-z]+)?)", r"_(\d+x\d+)(?:-|_)", r"_P(\d+\.\d+)mm")
        )
        if not (head and count and pitch):
            return None
        kind = head[1]
        return (
            kind.split("_")[0] if kind.startswith(("PinHeader", "PinSocket")) else kind,
            count[1],
            pitch[1],
        )

    # Chips

    def _chip(self) -> None:
        if self.same_code:
            self.say("good", "It has the same order code, so it is the same chip.", "job")
            if not self.ask.facts:
                self.shown |= {"supply", "level", "current"}
                if self._linear(self.w, self.old):
                    self._heat()
                return
        after = Wiring(self.after, {k: v for k, v in self.facts.items() if k != self.old.ref})
        if self._linear(self.w, self.old) and self._linear(after, self.part):
            self._regulator(after)
            return
        if not self.same_code:
            self.say(
                "open",
                f"Nothing shows that {self.new.value} does the same job as {self.old.value}. Compare the two data sheets.",
                "job",
            )
        self._supply()
        self._levels()
        self.shown.add("current")

    def _linear(self, w: Wiring, part: Part) -> bool:
        feed = next((f for f in w.feeds if f.ref == part.ref), None)
        library = (part.lib_id or "").partition(":")[0]
        traits = self.had if part is self.old else self.has
        jobs = {key_of(p) for p in part.pins}
        return (
            bool(feed and feed.dissipates)
            and "IN" in jobs
            and "OUT" in jobs
            and (library == "Regulator_Linear" or "type" in traits)
        )

    def _regulator(self, after: Wiring) -> None:
        old = next(f for f in self.w.feeds if f.ref == self.old.ref)
        new = next(f for f in after.feeds if f.ref == self.old.ref)
        kinds = [t.get("type", Fact("", "")).value for t in (self.had, self.has)]
        if "adjustable" in f"{self.new.description} {self.new.value}".lower() or any(
            key_of(p) == "ADJ" for p in self.new.pins
        ):
            self.say(
                "open",
                "It is an adjustable regulator. Its two resistors are not calculated here.",
                "job",
            )
        elif kinds[0] != kinds[1] and all(kinds):
            self.say(
                "bad",
                f"The old one makes a {kinds[0]} supply, the new one a {kinds[1]} one.",
                "job",
            )
        elif not all(kinds):
            self.say("open", "Whether both are linear regulators is not known.", "job")
        else:
            self.say("good", "Both are linear regulators with a fixed output.", "job")
        was = old.volts or (self.had["out"].number if "out" in self.had else None)
        stated = [
            x
            for x in (new.volts, self.has["out"].number if "out" in self.has else None)
            if x is not None
        ]
        named = self.b.level(old.net)
        if len(stated) == 2 and not near(*stated, 0.03):
            self.say(
                "open",
                f"Its output is stated as {volts(stated[0])} and as {volts(stated[1])}.",
                "supply",
            )
        elif not stated:
            self.say("open", "The voltage it makes is not stated.", "supply", ask="output 3.3V")
        elif was is None and named is None:
            self.say("open", f"The voltage of {old.net} is not known.", "supply")
        elif not all(near(stated[0], x, 0.03) for x in (was, named) if x is not None):
            self.say(
                "bad",
                f"It makes {volts(stated[0])}, but {old.net} needs {volts(was or named or 0)}.",
                "supply",
            )
        else:
            self.say("good", f"It makes {volts(stated[0])} for {old.net}, as before.", "supply")
        self._need("current", "amps", "current", amps, "1A")
        self._input(old.source, stated[0] if stated else was)
        self._heat()
        self.say(
            "note",
            "Which capacitors it needs at its input and output is not compared. Look into its data sheet.",
        )

    def _input(self, net: str, out: float | None) -> None:
        level = self.b.level(net)
        low, high, drop = (self.has.get(k) for k in ("low", "high", "dropout"))
        if level is None:
            self.say("open", f"The voltage of {net} at its input is not known.", "level", net=net)
            return
        self.by_name(net)
        if high is None:
            self.say(
                "open",
                f"It gets {volts(level)}. The highest input voltage it stands is not stated.",
                "level",
                net=net,
                ask="input to 15V",
            )
        elif level > high.number or (low and level < low.number):
            window = (
                f"{low.number:g} to {high.number:g} V" if low else f"at most {volts(high.number)}"
            )
            self.say(
                "bad",
                f"It takes {window} ({high.said}), but {net} has {volts(level)}.",
                "level",
                net=net,
            )
        else:
            self.say(
                "good",
                f"It gets {volts(level)} and stands {volts(high.number)} ({high.said}).",
                "level",
                net=net,
            )
        if out is None:
            return
        room = level - out
        if drop is None:
            if room < 3:
                self.say(
                    "open",
                    f"Only {volts(room)} lie between input and output. How much it needs is not stated.",
                    net=net,
                    ask="dropout 1.1V",
                )
        elif room < drop.number:
            self.say(
                "bad",
                f"It needs {volts(drop.number)} between input and output ({drop.said}), but gets {volts(room)}.",
                net=net,
            )
        else:
            self.say(
                "good",
                f"It needs {volts(drop.number)} between input and output ({drop.said}) and gets {volts(room)}.",
                net=net,
            )

    def _supply(self) -> None:
        low, high = self.has.get("low"), self.has.get("high")
        met = [
            (p, n)
            for p in self.new.pins
            if is_supply(p) and (n := self.meet.nets.get(p.number)) and not self.w.low(n)
        ]
        if not met:
            self.say("open", "Which pin takes the supply is not known.", "supply")
        for pin, net in met:
            level = self.level(net)
            if level is None:
                self.say(
                    "open",
                    f"The voltage of {net} on its {shown(pin)} is not known.",
                    "supply",
                    pin.number,
                    net,
                )
            elif high is None:
                self.say(
                    "open",
                    f"Its {shown(pin)} gets {volts(level)}. Its supply range is not stated.",
                    "supply",
                    pin.number,
                    net,
                    "supply 2.7-5.5V",
                )
            elif level > high.number or (low and level < low.number):
                self.say(
                    "bad",
                    f"It takes {low.number if low else 0:g} to {high.number:g} V ({high.said}), but {net} has {volts(level)}.",
                    "supply",
                    pin.number,
                    net,
                )
            else:
                self.by_name(net)
                self.say(
                    "good",
                    f"It takes {volts(level)} on {net} ({high.said}).",
                    "supply",
                    pin.number,
                    net,
                )

    def _levels(self) -> None:
        """Whether the chips on its signals work at a higher voltage than it does."""
        mine = [
            x
            for p in self.new.pins
            if is_supply(p) and (x := self.level(self.meet.nets.get(p.number)))
        ]
        most = self.has.get("signals")
        for pin in self.new.pins:
            net = self.meet.nets.get(pin.number)
            if not net or self.w.low(net) or self.w.rail(net):
                continue
            found = [
                (p.ref, max(x))
                for p, _ in self.b.chips(net)
                if p.ref != self.old.ref and (x := self.b.chip_levels(p)[0])
            ]
            for ref, level in found:
                if most and level > most.number * 1.1:
                    self.say(
                        "bad",
                        f"{ref} gives {volts(level)} on {net}, but its signals stand {volts(most.number)}.",
                        "level",
                        pin.number,
                        net,
                        refs=[ref],
                    )
                elif not most and mine and level > max(mine) * 1.1:
                    self.say(
                        "open",
                        f"{ref} gives {volts(level)} on {net}, and it runs from {volts(max(mine))}. Whether it stands that is not stated.",
                        "level",
                        pin.number,
                        net,
                        "signals 5V",
                        [ref],
                    )
        self.shown.add("level")

    # The result

    @property
    def state(self) -> str:
        states = {r.state for r in self.reasons}
        return "no" if "bad" in states else "unknown" if "open" in states else "yes"

    def pairs(self) -> list[Pair]:
        found = []
        for pin in self.new.pins:
            n = pin.number
            wrong = [r.state for r in self.reasons if r.pin == n and r.state in {"bad", "open"}]
            state = (
                "no" if "bad" in wrong else "unknown" if wrong or n not in self.meet.why else "yes"
            )
            if (
                state == "yes"
                and not self.new.numbered
                and pin.etype != "free"
                and self.kind not in PLAIN | {"J"}
            ):
                state = "unknown"
            twin = self.meet.old.get(n)
            found.append(Pair(number=n, name=pin.name.strip("~"), old=twin.number if twin else "", old_name=twin.name.strip("~") if twin else "",
                              net=self.meet.nets.get(n), state=state, why=self.meet.why.get(n, "") if state == "yes" else ""))  # fmt: skip
        return found

    def result(self, same_pads: bool | None = None) -> Result:
        pairs = self.pairs()
        if self.state == "yes" and any(p.state != "yes" for p in pairs):
            self.say("open", "Not every pin of the new part has a reason that shows it is right.")
        order = {"bad": 0, "open": 1, "note": 2, "good": 3}
        reasons = sorted(self.reasons, key=lambda r: order[r.state])
        headline = CLEAR if self.state == "yes" else reasons[0].text
        return Result(
            ref=self.old.ref, old=self.old.value, new=self.new.value, old_footprint=self.old.footprint or "",
            new_footprint=self.new.footprint or "", state=self.state, headline=headline, pairs=pairs, reasons=reasons,
            same_pads=same_pads, can_make=self.meet.whole and bool(self.new.numbered or self.kind in PLAIN) and self.state != "no" and same_pads is not None, not_compared=NOT_COMPARED,
        )  # type: ignore[arg-type]  # fmt: skip
