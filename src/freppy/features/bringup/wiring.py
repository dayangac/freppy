from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

from ...checks import names, values
from ...checks.circuit import Circuit
from ...models import Design, Part, PartFacts, Pin

IN = {"IN", "VIN", "VI", "PVIN", "AVIN", "VREGIN", "+VIN"}
OUT = {"OUT", "VOUT", "VO", "OUTPUT", "+VO", "+VOUT", "3V3OUT", "VREG"}
SWITCH = {"SW", "LX", "PH"}
_LOW = re.compile(r"(?:^|[_\-\s.])(?:[ADPS]?GND[ADP]?|VSS|0V)(?:$|[_\-\s.])", re.IGNORECASE)
_VOLTS = re.compile(r"([+-]?)(\d{1,3})V(\d{0,2})(?=$|[_\-\s])|([+-]?)(\d{1,3}\.\d+)V(?=$|[_\-\s])")
_OUT_VOLTS = re.compile(r"(\d)V(\d{1,2})_?(?:OUT)?")
# Families whose symbols in the KiCad 9 library call the number after the hyphen the fixed output.
_FAMILY = (
    r"A[MZ]S?1117|LM1117|LT1117|NCP1117|LM108[45]|LT108[3-6]|LT158[457]|LT1129|LT176[12]|LT196[23]|"
    r"LM257[4-6]|GL2576|LM259[4-6]|LM267[245]|XL1509|LM2931|LM2936|LM3480|LP295[01]|LP298[578]|"
    r"LP3869[13]|LP396[36]|LP3982|LP5907|LP5912|LTC3406|LTC3525|MIC5205|MIC5219|MIC5317|MIC5353|"
    r"MIC536[56]|MIC550[14]|AP2112|AP2127|AP2204|ADP7142|SPX2920|TC2014|TC2015|TC2185"
)
_NUMBER = r"(\d{1,2}(?:\.\d{1,2}|V\d{1,2})?)(?=V?(?:[^0-9.V]|$))"
_FIXED = re.compile(rf"(?:{_FAMILY})[A-Z0-9]{{0,6}}-{_NUMBER}")
_MODULE = re.compile(rf"(?:R-78[A-Z]{{0,2}}|OKI-78SR-){_NUMBER}")
_FIXED_MOST = 15.0
# A net named after a supply that only watches or switches it.
_SIGNAL = re.compile(
    r"(?:^|[_\-\s.])(?:V?FB\d?|FEEDBACK|EN|ENABLE|PG|PGOOD|PWRGD|MON|DIV|ADC\d*|V?SENSE?\d?|SNS|ADJ|COMP|FAULT|OK|INT|LED|DET|DETECT|PWM|TACH|TOL|LEVEL|LVL|[TR]XD?\d?|CTRL|CTL|STAT|STATUS|ALERT|IRQ|GPIO\d*|SIG|RST|RESET|SCL|SDA|CLK|DATA|TRIG|BTN)(?:$|[_\-\s.])",
    re.IGNORECASE,
)
_FEEDBACK = {"FB", "VFB", "ADJ", "VADJ", "FEEDBACK", "VSENSE", "SET", "ISET", "VSET"}
_NEGATIVE = re.compile(r"337|\b79[LM]?\d\d|negative", re.IGNORECASE)
_TVS = re.compile(r"TVS|zener|ESD|_Z|LED", re.IGNORECASE)
_AC = re.compile(
    r"^(?:AC\d?|AC_?[LN]|MAINS.*|LINE|NEUTRAL|LIVE|230V.*|115V.*|110V.*|120VAC.*|L_IN|N_IN)$",
    re.IGNORECASE,
)
_AC_PIN = re.compile(r"^(?:AC|~$)", re.IGNORECASE)
_78XX = re.compile(
    r"(?:LM|L|UA|MC|KA|KIA|NJM|TA|TS|AN|BA|CJ)?78[LMT]?(05|06|08|09|12|15|18|24)(?!\d)"
)
# Cards and test plugs take power from the board and never bring it.
_TAKES_POWER = re.compile(r"Connector_Card|SD_Card|micro_?SD|SIM_?Card|Tag-Connect", re.IGNORECASE)
_BRINGS_POWER = re.compile(
    r"USB|power|supply|batt?(?:ery)?\b|barrel|\bDC\b|\bV?IN(?:PUT)?\b|input|mains|lipo|\bPSU\b|solar",
    re.IGNORECASE,
)
_LITTLE = 1.0


@dataclass(frozen=True)
class Link:
    """A part that joins two nets for direct current. `closed` is None if a person decides it."""

    ref: str
    a: str
    b: str
    what: str
    closed: bool | None = True
    drop: bool = False

    def says(self) -> str:
        state = {True: "", False: ", open as drawn", None: ", set by hand or by a signal"}
        return f"{self.what} {self.ref}{state[self.closed]}"


@dataclass(frozen=True)
class Feed:
    """A regulator: `volts` is set when its part number or its divider states the output."""

    ref: str
    source: str
    net: str
    volts: float | None = None
    reason: str = ""
    dissipates: bool = False
    # The two resistors that set it.
    pair: str = ""

    def says(self) -> str:
        return f"regulator {self.ref}"


@dataclass
class Rail:
    net: str
    volts: float | None = None
    why: str = ""
    datasheet: bool = False
    # Why no voltage is given although a regulator makes this supply.
    doubt: str = ""
    ground: str | None = None
    feeds: list[Feed] = field(default_factory=list)
    path: list[Link | Feed] = field(default_factory=list)
    entry: tuple[Part, Pin] | None = None
    depth: int = 0


class Wiring:
    """What supplies what on one board."""

    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self.c = Circuit(design, facts)

    def low(self, net: str | None) -> bool:
        """A ground, also one with a name of its own such as GND-HV."""
        if not net or names.is_auto(net):
            return False
        return names.is_ground(net) or bool(_LOW.search(names.leaf(net)))

    def ac(self, net: str | None) -> bool:
        return bool(net) and bool(_AC.match(names.leaf(net)))

    def is_signal(self, net: str) -> bool:
        """3V3_FB and 5V_EN are named after a supply and are none, unless a chip runs from them."""
        name = names.leaf(net)
        extra = _VOLTS.match(name) and _VOLTS.sub("", name, count=1).strip("_-. ")
        if not _SIGNAL.search(name) and not (extra and self._at_a_port(net)):
            return False
        made = any(f.net == net for f in self.feeds)
        return not made and not any(self._takes(p, pin) for p, pin in self.c.on(net))

    def _at_a_port(self, net: str) -> bool:
        """Whether firmware reads or drives this net."""
        from .pins import code_of, family_of

        return any(code_of(pin.name) and family_of(self.c, part) for part, pin in self.c.chips(net))

    def named_volts(self, net: str) -> float | None:
        if names.is_auto(net) or self.low(net) or self.is_signal(net):
            return None
        if (known := self.c.volts(net)) is not None:
            return known
        match = _VOLTS.match(names.leaf(net))
        if not match:
            return None
        if match[5]:
            return float(match[4] + match[5])
        return float(f"{match[1]}{match[2]}.{match[3] or 0}")

    @cached_property
    def links(self) -> list[Link]:
        found = []
        for part in self.c.parts:
            kind = self.c.kind(part)
            nets = [n for p in part.pins if (n := self.c.net(part, p))]
            if kind in {"F", "FB", "L", "R"} and len(part.pins) == 2 and len(set(nets)) == 2:
                if kind == "R" and not self.c.is_short(part, _LITTLE):
                    continue
                what = {"F": "fuse", "FB": "ferrite bead", "L": "inductor", "R": "link"}[kind]
                found.append(Link(part.ref, nets[0], nets[1], what))
            elif kind == "D" and len(part.pins) == 2 and len(set(nets)) == 2:
                ends = self.diode(part)
                if ends and not _TVS.search(f"{part.lib_id} {part.value} {part.footprint}"):
                    found.append(Link(part.ref, ends[0], ends[1], "diode", drop=True))
            elif kind == "JP":
                found += self._jumper(part)
            elif kind == "SW" and len(set(nets)) == 2:
                found.append(Link(part.ref, *sorted(set(nets)), "switch", closed=None))
            elif kind == "Q":
                ends = {
                    t: self.c.net(part, p) for p in part.pins for t in self.c.pin_tokens(part, p)
                }
                source = ends.get("S") or ends.get("SOURCE")
                drain = ends.get("D") or ends.get("DRAIN")
                if source and drain and source != drain and not self.low(source):
                    found.append(Link(part.ref, drain, source, "transistor", closed=None))
        return found

    def _jumper(self, part: Part) -> Iterator[Link]:
        text = f"{part.lib_id} {part.footprint}"
        joined = re.search(r"Bridged(\d*)", text)
        pins = [(p, n) for p in part.pins if (n := self.c.net(part, p))]
        for i, (p, a) in enumerate(pins):
            for q, b in pins[i + 1 :]:
                if a == b or {p.number, q.number} == {"1", "3"}:
                    continue
                shut = bool(joined) and (not joined[1] or {p.number, q.number} <= set(joined[1]))
                state = shut if joined or re.search(r"Open", text) else None
                yield Link(part.ref, a, b, "jumper", closed=state)

    def diode(self, part: Part) -> tuple[str, str] | None:
        """Anode and cathode net."""
        anode = cathode = None
        for pin in part.pins:
            found = self.c.pin_tokens(part, pin)
            anode = self.c.net(part, pin) if found & {"A", "ANODE"} else anode
            cathode = self.c.net(part, pin) if found & {"K", "C", "CATHODE"} else cathode
        return (anode, cathode) if anode and cathode else None

    @cached_property
    def feeds(self) -> list[Feed]:
        found = []
        for part in self.c.of_kind("U", "?", "D"):
            ins, outs, switched = set(), set(), False
            for pin in part.pins:
                net, found_names = self.c.net(part, pin), self.c.pin_tokens(part, pin)
                if not net or self.low(net):
                    continue
                mains = bool(_AC_PIN.match(pin.name))
                if found_names & IN or mains:
                    ins.add(net)
                if found_names & OUT or (pin.name == "+" and self.c.kind(part) == "D"):
                    outs.add(net)
                if found_names & SWITCH:
                    coils = {far for _, far in self.c.neighbours(net, "L")}
                    outs |= {n for n in coils if not self.low(n)}
                    switched = switched or bool(coils)
            outs -= ins
            if not ins or not outs:
                continue
            for net in sorted(outs):
                volts, why = self._set_volts(part, net)
                pair = re.match(r"R\S* \(.*?\) and R\S* \(.*?\)", why)
                source = min(ins)
                linear = not switched and not self.ac(source) and self.c.kind(part) != "D"
                found.append(
                    Feed(part.ref, source, net, volts, why, linear, pair[0] if pair else "")
                )
        return found

    def _held_to(self, part: Part, pin: Pin, net: str) -> str | None:
        """What the reference of a feedback pin is measured against: "ground", "output" or None."""
        others = [p for p in part.pins if p is not pin and not p.no_connect]
        if _NEGATIVE.search(f"{part.mpn or ''} {part.value} {part.lib_id or ''}"):
            return None
        grounded = any(
            names.is_ground_pin(self.c.pin_name(part, p)) and self.low(self.c.net(part, p))
            for p in others
        )
        kind = self.c.pin_tokens(part, pin)
        if grounded and kind & {"FB", "VFB", "FEEDBACK", "VSENSE"}:
            return "ground"
        # Input, output and ADJ are all there is, so nothing else can hold the reference.
        plain = all(self.c.net(part, p) == net or self.c.pin_tokens(part, p) & IN for p in others)
        return "output" if plain and kind & {"ADJ", "VADJ"} else None

    def _set_volts(self, part: Part, net: str) -> tuple[float | None, str]:
        from ...checks.rules.power import reference

        sheet = self.c.facts.get(part.ref)
        for pin in part.pins:
            if not self.c.pin_tokens(part, pin) & _FEEDBACK:
                continue
            own = self.c.net(part, pin)
            legs = self.c.neighbours(own or "", "R")
            top = [p for p, far in legs if far == net]
            bottom = [p for p, far in legs if self.low(far)]
            known = reference(sheet) if sheet else None
            if len(legs) != 2 or len(top) != 1 or len(bottom) != 1 or not known or known[0] <= 0:
                return None, ""
            high, low = (values.resistance(p[0].value) for p in (top, bottom))
            if not high or not low:
                return None, ""
            page = known[1].cite.page if known[1].cite else None
            says = f"datasheet page {page}" if page else "datasheet"
            pair, held = (
                f"{top[0].ref} ({top[0].value}) and {bottom[0].ref} ({bottom[0].value})",
                self._held_to(part, pin, net),
            )
            if held == "ground":
                return known[0] * (1 + high / low), (
                    f"{pair} divide it down to the {known[0]:g} V reference of {part.ref} ({says})"
                )
            if held == "output":
                out = next(p.name for p in part.pins if self.c.net(part, p) == net)
                return known[0] * (1 + low / high), (
                    f"{pair} add to the {known[0]:g} V reference between {out} and {pin.name} "
                    f"of {part.ref} ({says})"
                )
            return None, (
                f"{pair} set it, but it is not certain whether the reference of {part.ref} is "
                "measured against ground or against the output."
            )
        made = {
            self.c.net(part, p) for p in part.pins if self.c.pin_tokens(part, p) & (OUT | SWITCH)
        }
        if len(made - {None}) > 1:
            return None, ""
        for text in (part.mpn, part.value, (part.lib_id or "").rpartition(":")[2]):
            # What stands after a space, such as 20V 500mA, is a rating.
            text = (text or "").strip().split(" ")[0]
            if match := _78XX.match(text.upper()):
                return float(match[1]), f"{text} is a fixed {int(match[1])} V regulator"
            found = _FIXED.match(text.upper()) or _MODULE.match(text.upper())
            if not found or re.search(r"\d/\d", text):
                continue
            number = float(found[1].replace("V", "."))
            if 0.5 <= number <= (5 if "1117" in found[0] else _FIXED_MOST):
                return number, f"the part number {text} of {part.ref} says {number:g} V"
        return None, ""

    def _takes(self, part: Part, pin: Pin) -> bool:
        """Whether this pin makes its net a supply."""
        if self.c.kind(part) == "BT":
            return "+" in pin.name or (not pin.name.strip("~") and pin.number == "1")
        if self.c.kind(part) != "U" or pin.no_connect:
            return False
        name = self.c.pin_name(part, pin)
        if names.is_ground_pin(name) or re.search(r"REF|CAP|VCP", name.upper()):
            return False
        if pin.etype == "power_out":
            return bool(_OUT_VOLTS.fullmatch(name.upper()))
        return names.is_power_pin(name) or pin.etype == "power_in"

    @cached_property
    def rails(self) -> list[Rail]:
        found: dict[str, Rail] = {}
        made = {f.net for f in self.feeds}
        for net in self.c.net_names:
            conns = self.c.on(net)
            if self.low(net) or self.ac(net) or not conns:
                continue
            named = not self.is_signal(net) and (
                names.supply(net)[0] or self.named_volts(net) is not None
            )
            if named or net in made or any(self._takes(p, pin) for p, pin in conns):
                found[net] = Rail(net)
        for rail in found.values():
            rail.feeds = [f for f in self.feeds if f.net == rail.net]
            rail.ground = self._ground(rail.net)
        for rail in found.values():
            self._path(rail)
        for rail in found.values():
            self._volts(rail, found)
        for rail in found.values():
            self._too_high(rail, found)
        return sorted(found.values(), key=lambda r: (r.depth, r.net))

    def _ground(self, net: str) -> str | None:
        """The ground that shares most parts with the supply."""
        count: dict[str, int] = defaultdict(int)
        for part, _ in self.c.on(net):
            for low in {n for p in part.pins if self.low(n := self.c.net(part, p))}:
                count[low] += 1
        if count:
            return max(sorted(count), key=lambda n: count[n])
        lows = [n for n in self.c.net_names if self.low(n)]
        return lows[0] if len(lows) == 1 else None

    def entry_pin(self, net: str) -> tuple[int, Part, Pin] | None:
        """The connector or battery on a net that most likely brings the power."""
        found = []
        for part, pin in self.c.on(net):
            kind, text = self.c.kind(part), f"{part.value} {part.footprint} {part.lib_id}"
            if kind == "BT":
                found.append((0, part, pin))
            elif kind == "J" and not _TAKES_POWER.search(text):
                found.append(
                    (0 if _BRINGS_POWER.search(f"{part.value} {part.lib_id}") else 1, part, pin)
                )
        return min(found, key=lambda x: (x[0], x[1].ref, x[2].number), default=None)

    def _path(self, rail: Rail) -> None:
        """The way back from a supply to the connector or battery that most likely feeds it."""
        queue: list[tuple[str, list[Link | Feed]]] = [(rail.net, [])]
        seen, ends = {rail.net}, []
        longest: list[Link | Feed] = []
        while queue:
            net, path = queue.pop(0)
            longest = max(longest, path, key=len)
            feeds = [f for f in self.feeds if f.net == net]
            if not feeds and (entry := self.entry_pin(net)):
                # A connector behind a regulator hands the supply out.
                made = any(isinstance(s, Feed) for s in path)
                ends.append((entry[0], not made, len(path), len(ends), entry[1:], path))
            steps: list[tuple[str, Link | Feed]] = [(f.source, f) for f in feeds]
            if not feeds:
                for link in self.links:
                    if link.b == net:
                        steps.append((link.a, link))
                    elif link.a == net and not link.drop:
                        steps.append((link.b, link))
            for far, step in steps:
                if far not in seen and not self.low(far):
                    seen.add(far)
                    queue.append((far, [*path, step]))
        if ends:
            *_, rail.entry, rail.path = min(ends, key=lambda e: e[:4])
        else:
            rail.path = longest
        rail.depth = len(rail.path) if rail.entry else 50 + len(rail.path)

    def _volts(self, rail: Rail, rails: dict[str, Rail]) -> None:
        named = self.named_volts(rail.net)
        if named is not None:
            rail.volts, rail.why = named, "the net name"
            if names.leaf(rail.net).upper().lstrip("+") in {"VBUS", "USB_VBUS", "VUSB"}:
                rail.why = "USB supplies 5 V"
            return
        for feed in rail.feeds:
            if feed.volts is not None:
                rail.volts, rail.why = feed.volts, feed.reason
                rail.datasheet = "reference" in feed.reason
                return
        rail.doubt = next((f.reason for f in rail.feeds if f.reason), "")
        for part, pin in self.c.on(rail.net):
            if pin.etype == "power_out" and (m := _OUT_VOLTS.fullmatch(pin.name.upper())):
                rail.volts = float(f"{m[1]}.{m[2]}")
                rail.why = f"the name of {part.ref} pin {pin.number}, {pin.name}"
                return
        for link in self.links:
            far = link.b if link.a == rail.net else link.a if link.b == rail.net else None
            if not far or link.drop or not link.closed:
                continue
            if (volts := self.named_volts(far)) is not None:
                rail.volts, rail.why = volts, f"{link.what} {link.ref} joins it to {far}"
                return

    def _input(self, feed: Feed, rails: dict[str, Rail]) -> tuple[float, str] | None:
        """The highest voltage that reaches a regulator, also through diodes and fuses."""
        seen, queue, found = {feed.source}, [feed.source], []
        while queue:
            net = queue.pop()
            if net in rails and (volts := rails[net].volts) is not None:
                found.append((volts, net))
                continue
            for link in self.links:
                far = (
                    link.a if link.b == net else link.b if link.a == net and not link.drop else None
                )
                if far and far not in seen and not self.low(far):
                    seen.add(far)
                    queue.append(far)
        return max(found, default=None)

    def _drop(self, ref: str) -> float:
        sheet, found = self.c.facts.get(ref), []
        for limit in sheet.limits if sheet else []:
            if re.search(r"drop-?\s?out", limit.parameter, re.IGNORECASE):
                ends = (limit.max, limit.typ, limit.min)
                volts = next(
                    (values.in_unit(x, limit.unit, "V") for x in ends if x is not None), None
                )
                found.append(volts or 0.0)
        return max(found, default=0.0)

    def _too_high(self, rail: Rail, rails: dict[str, Rail]) -> None:
        """A linear regulator gives less than it gets, so a higher result is no expected value."""
        feed = next((f for f in rail.feeds if f.dissipates and f.reason == rail.why), None)
        if not feed or rail.volts is None or not (given := self._input(feed, rails)):
            return
        drop = self._drop(feed.ref)
        if rail.volts <= given[0] - drop and rail.volts < given[0]:
            return
        need = f" and needs {drop:g} V more than it gives" if drop else ""
        rail.doubt = (
            f"{f'{feed.pair} would give {rail.volts:.3g} V' if feed.pair else feed.reason}, but {feed.ref} is a linear "
            f"regulator, gets {given[0]:g} V from {given[1]}{need}. "
            + ("Check the values of these two resistors." if feed.pair else "Check the part.")
        )
        rail.volts, rail.why, rail.datasheet = None, "", False

    def rail(self, net: str | None) -> Rail | None:
        return next((r for r in self.rails if r.net == net), None)

    def level(self, net: str | None) -> float | None:
        if self.low(net):
            return 0.0
        found = self.rail(net)
        return found.volts if found else None

    @cached_property
    def _resistors(self) -> tuple[dict[str, int], np.ndarray]:
        """Conductance between nets through resistors, beads, coils, fuses and shut jumpers."""
        edges = [(k.a, k.b, 1e-3) for k in self.links if k.closed and not k.drop]
        for part in self.c.of_kind("R"):
            nets = [n for p in part.pins if (n := self.c.net(part, p))]
            ohm = values.resistance(part.value)
            if len(part.pins) == 2 and len(set(nets)) == 2 and ohm and ohm > _LITTLE:
                edges.append((nets[0], nets[1], ohm))
        index = {n: i for i, n in enumerate(sorted({x for a, b, _ in edges for x in (a, b)}))}
        table = np.zeros((len(index), len(index)))
        for a, b, ohm in edges:
            i, j = index[a], index[b]
            table[i, i] += 1 / ohm
            table[j, j] += 1 / ohm
            table[i, j] -= 1 / ohm
            table[j, i] -= 1 / ohm
        return index, table

    def ohms(self, a: str, b: str) -> float | None:
        """Resistance through the resistors alone. None if they make no path."""
        index, table = self._resistors
        if a not in index or b not in index:
            return None
        i, j = index[a], index[b]
        reached, queue = {i}, [i]
        while queue:
            for k in np.flatnonzero(table[queue.pop()]):
                if k not in reached:
                    reached.add(int(k))
                    queue.append(int(k))
        if j not in reached:
            return None
        keep = [k for k in sorted(reached) if k != j]
        current = np.zeros(len(keep))
        current[keep.index(i)] = 1.0
        found = float(np.linalg.solve(table[np.ix_(keep, keep)], current)[keep.index(i)])
        return found if math.isfinite(found) else None

    def straps(self, net: str) -> list[tuple[Part, str]]:
        """Resistors from a signal to a supply or ground."""
        return [
            (p, far)
            for p, far in self.c.neighbours(net, "R")
            if self.low(far) or self.rail(far) is not None
        ]
