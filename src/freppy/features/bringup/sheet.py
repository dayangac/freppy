from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict

from ...checks import names, values
from ...checks.control import control_kind
from ...checks.rules.power import _SUPPLY_PARAMETER, _limits
from ...models import Cite, Design, Pad, Part, PartFacts, Pin
from . import geometry
from .hazards import dangerous, hazards
from .model import Expect, Look, Place, Sheet, Step
from .pins import _is_led, controllers, family_of
from .signals import role_of
from .wiring import Feed, Link, Rail, Wiring

MOST_PLACES = 12
LIVE = "Dangerous voltage is on this board while it is on: only with trained help."
_POLAR = re.compile(r"Device:C(?:P|_Polarized)|:?CP_|Tantal|Elec", re.IGNORECASE)
_FREQUENCY = re.compile(r"(\d+(?:\.\d+)?)\s?([kM])(?:Hz)?\b", re.IGNORECASE)
_CONTROL = {"reset", "boot", "enable", "shutdown", "standby", "output_enable"}
_SPOKEN = {
    "reset": "reset", "boot": "boot", "enable": "enable", "shutdown": "shutdown",
    "standby": "standby", "output_enable": "output enable",
}  # fmt: skip


def volts(value: float) -> str:
    return f"{value:.3g} V" if abs(value) < 100 else f"{value:.0f} V"


def ohms(value: float) -> str:
    for scale, unit in ((1e6, "MΩ"), (1e3, "kΩ")):
        if value >= scale:
            return f"{value / scale:.3g} {unit}"
    return f"{value:.3g} Ω"


def control_of(name: str) -> tuple | None:
    """Like control_kind, and also the numbered standby pins of double chips."""
    if found := control_kind(name):
        return found
    return ("standby", None) if re.fullmatch(r"STB(?:Y)?\d?", name.upper()) else None


class Maker:
    def __init__(self, design: Design, facts: dict[str, PartFacts]) -> None:
        self.design, self.facts = design, facts
        self.w = Wiring(design, facts)
        self.c = self.w.c
        self.pads = geometry.pads_by_part(design.board)
        self.bad = dangerous(self.w)
        self.steps: list[Step] = []
        self.controlled: set[str] = set()
        kinds = {r.net: "supply" for r in self.w.rails}
        kinds |= {n: "ground" for n in self.c.net_names if self.w.low(n)}
        dnp = {p.ref for p in design.parts if p.dnp}
        self.bridges = geometry.bridges(design, kinds, dnp)

    def add(self, group: str, slug: str, title: str, do: str, known: str, **more) -> None:
        if self.bad and group in {"supplies", "control", "signals"}:
            more["danger"] = True
            do = f"{LIVE} {do}"
        taken = {s.id for s in self.steps}
        base = f"{group}:{slug}"
        name, count = base, 1
        while name in taken:
            count += 1
            name = f"{base}:{count}"
        places = more.pop("places", [])
        more["more_places"] = max(0, len(places) - MOST_PLACES)
        self.steps.append(
            Step(
                id=name,
                group=group,
                title=title,
                do=do,
                known=known,
                places=places[:MOST_PLACES],
                **more,
            )  # type: ignore[arg-type]
        )

    # Places

    def place(self, part: Part, pin: Pin | None = None, note: str = "") -> Place:
        pad = None
        if pin:
            own = [p for p in self.pads.get(part.ref, []) if p.number == pin.number]
            pad = max(own, key=lambda p: p.width * p.height, default=None)
        found = Place(ref=part.ref, note=note)
        if pin:
            name = pin.name.strip("~")
            found.pin, found.net = pin.number, self.c.net(part, pin)
            found.name = "" if name.startswith("Pin_") or name == pin.number else name
        if pad:
            found.x, found.y, found.side = round(pad.x, 3), round(pad.y, 3), geometry.side_of(pad)
        return found

    def _ease(self, part: Part, pin: Pin) -> tuple:
        """How easy it is to hold a probe there; smaller is better."""
        own = [p for p in self.pads.get(part.ref, []) if p.number == pin.number]
        pad = max(own, key=lambda p: p.width * p.height, default=None)
        kind = self.c.kind(part)
        size = -min(pad.width, pad.height) if pad else 0
        if kind == "TP":
            rank = 0
        elif kind == "J":
            rank = 1 if pad is None or pad.drill else 2.5
        elif pad and pad.drill:
            rank = 2
        elif kind in {"C", "L", "D", "F", "FB"}:
            rank = 3
        elif kind == "R":
            rank = 4
        else:
            rank = 5
        # Without copper there is nothing to touch.
        return (
            self.design.board is not None and pad is None,
            rank,
            round(size, 2),
            part.ref,
            pin.number,
        )

    def spot(self, net: str | None, near: Place | None = None) -> Place | None:
        conns = self.c.on(net)
        if not conns:
            return None
        if near and near.x is not None:

            def cost(conn):
                place = self.place(*conn)
                far = (
                    1e9
                    if place.x is None
                    else ((place.x - near.x) ** 2 + (place.y - near.y) ** 2) ** 0.5
                )
                missing, rank, *rest = self._ease(*conn)
                return (missing, rank * 6 + far, *rest)

            return self.place(*min(conns, key=cost))
        return self.place(*min(conns, key=lambda x: self._ease(*x)))

    # Steps

    def look(self) -> None:
        self._older_board()
        self._faults()
        chips = []
        for part in self.c.parts:
            if (
                self.c.kind(part) not in {"U", "Q"}
                or len(part.pins) < 3
                or not self.pads.get(part.ref)
            ):
                continue
            first = part.pin("1") or part.pin("A1")
            if first and (said := geometry.turned(self.pads[part.ref], first.number)):
                chips.append(self.place(part, first, said))
        if chips:
            self.add(
                "look", "pin1", "Pin 1 of each chip",
                "Compare the dot or notch on every chip with its place on the board.",
                "circuit", why="Positions come from the board file.", places=chips,
            )  # fmt: skip
        ends = []
        for part in self.c.of_kind("D"):
            if len(part.pins) != 2 or re.search(
                r"D_TVS$|A1", f"{part.lib_id}" + "".join(p.name for p in part.pins)
            ):
                continue
            cathode = next(
                (p for p in part.pins if self.c.pin_tokens(part, p) & {"K", "C", "CATHODE"}), None
            )
            if not cathode:
                continue
            said = geometry.turned(self.pads.get(part.ref, []), cathode.number)
            on = self.c.net(part, cathode)
            ends.append(
                self.place(
                    part, cathode, f"cathode{f' {said}' if said else ''}, on {on or 'no net'}"
                )
            )
        if ends:
            self.add(
                "look", "diodes", "Diodes and LEDs the right way round",
                "The band of a diode and the marked end of an LED is the cathode.",
                "circuit", why="Pin names come from the symbols. Check the mark of an LED in its datasheet.", places=ends,
            )  # fmt: skip
        plus = []
        for part in self.c.parts:
            polar = self.c.kind(part) == "C" and (
                _POLAR.search(f"{part.lib_id} {part.footprint}")
                or any(p.name in {"+", "-"} for p in part.pins)
            )
            if not polar and self.c.kind(part) != "BT":
                continue
            pin = next((p for p in part.pins if "+" in p.name), part.pin("1"))
            if pin:
                said = geometry.turned(self.pads.get(part.ref, []), pin.number)
                plus.append(
                    self.place(
                        part,
                        pin,
                        f"plus{f' {said}' if said else ''}, on {self.c.net(part, pin) or 'no net'}",
                    )
                )
        if plus:
            self.add(
                "look", "polar", "Plus side of capacitors and batteries",
                "Most electrolytic capacitors mark minus with a stripe, most tantalum ones mark plus.",
                "circuit", places=plus,
            )  # fmt: skip
        if self.bridges:
            places = []
            for gap, a, b in self.bridges:
                note = f"{a.net} next to {b.ref} pin {b.number} ({b.net}), {gap:.2f} mm apart"
                places.append(Place(ref=a.ref, pin=a.number, net=a.net, x=round((a.x + b.x) / 2, 3),
                                    y=round((a.y + b.y) / 2, 3), side=_common(a, b), note=note))  # fmt: skip
            self.add(
                "look", "bridges", "Solder between supply pads",
                "Look with a magnifier for solder that joins these neighbours, the closest first.",
                "circuit", why=f"Pads of different supplies up to {geometry.BRIDGE_MM:g} mm apart, from the board file.",
                places=places,
            )  # fmt: skip
        open_jumpers = [k for k in self.w.links if k.what == "jumper"]
        if open_jumpers:
            places, said = [], []
            for link in open_jumpers:
                part = self.design.part(link.ref)
                state = {True: "closed", False: "open", None: "not known"}[link.closed]
                places.append(
                    self.place(part, part.pins[0], f"{link.a} to {link.b}: {state} as drawn")
                )
                said.append(state)
            self.add(
                "look", "jumpers", "Jumpers", "Set each jumper as you need it before you switch on.",
                "circuit", places=places,
            )  # fmt: skip

    def _older_board(self) -> None:
        """The person holds what the board file says, and this sheet follows the circuit."""
        pairs: dict[tuple[str, str], str | None] = {
            (ref, p.number): p.net for ref, pads in self.pads.items() for p in pads
        }
        count = Counter(n for n in pairs.values() if n)
        maps: dict[str, Counter[str]] = defaultdict(Counter)
        seen = [(part, pin, pairs[key]) for part in self.c.parts for pin in part.pins
                if (key := (part.ref, pin.number)) in pairs]  # fmt: skip
        for _, pin, on in seen:
            if pin.net and on:
                maps[pin.net][on] += 1
        odd = []
        for part, pin, on in seen:
            if pin.net:
                usual = maps[pin.net].most_common(1)
                wrong = (
                    on != usual[0][0]
                    if usual
                    else sum(self.c.net(p, q) == pin.net for p, q in self.c.on(pin.net)) > 1
                )
            else:
                wrong = bool(on) and count[on] > 1
            if wrong:
                odd.append(self.place(part, pin, f"{on or 'no net'} on the board"))
        if odd:
            self.add(
                "look", "differs", "The board and the circuit differ",
                "At these pads the board file has another net than the circuit. This sheet follows the circuit, so "
                "it can be wrong for the board in your hand.",
                "circuit", places=odd, danger=True,
            )  # fmt: skip

    def _faults(self) -> None:
        from ...checks import run_checks

        found = [
            f for f in run_checks(self.design, self.facts) if f.severity == "error" and not f.is_gap
        ]
        for finding in found[:8]:
            places = []
            for loc in finding.locations:
                part = self.design.part(loc.ref) if loc.ref else None
                if part:
                    places.append(self.place(part, part.pin(loc.pin) if loc.pin else None))
            proof = "datasheet" if any(x.page for x in finding.evidence) else "circuit"
            self.add(
                "look", f"fault:{finding.rule}:{finding.locations[0].ref if finding.locations else ''}",
                finding.title, f"The checks report an error. Settle it before you switch on. {finding.detail}",
                proof, cites=[x for x in finding.evidence if x.page], places=places, danger=True,
            )  # fmt: skip

    def _bridged(self, net: str) -> tuple[list[str], list[str]]:
        near = [(a, b) for _, a, b in self.bridges if net in (a.net, b.net)][:3]
        return [f"{a.ref} pin {a.number} and {b.ref} pin {b.number}" for a, b in near], [
            r for a, b in near for r in (a.ref, b.ref)
        ]

    def resistance(self) -> None:
        for rail in self.w.rails:
            if not rail.ground:
                self.add(
                    "resistance", rail.net, f"{rail.net} to ground",
                    "It is not known which ground belongs to this supply, so no reading is given.", "unknown",
                )  # fmt: skip
                continue
            red = self.spot(rail.net)
            known = self.w.ohms(rail.net, rail.ground)
            expect = None
            if known is not None:
                why = (
                    f"The resistors on the board alone make {ohms(known)}. Chips can only lower it."
                )
                expect = Expect(unit="Ω", high=known, range_from="the resistors on the board")
            else:
                why = "No resistor joins it to ground. What the chips add is not known."
                expect = Expect(unit="Ω")
            pairs, refs = self._bridged(rail.net)
            users = [
                p.ref for p, _ in self.c.on(rail.net) if self.c.kind(p) in {"U", "D", "C", "Q"}
            ]
            look = (
                [
                    Look(
                        when="low",
                        text=f"Solder between {'; '.join(pairs)}",
                        refs=refs,
                        nets=[rail.net],
                    )
                ]
                if pairs
                else []
            )
            if users:
                look.append(
                    Look(
                        when="low",
                        text=f"A shorted or turned part on {rail.net}: {_some(users)}",
                        refs=users[:12],
                        nets=[rail.net],
                    )
                )
            if known is not None:
                near = [p.ref for p, _ in self.c.neighbours(rail.net, "R")]
                look.append(
                    Look(
                        when="high",
                        text=f"A resistor that is missing or not soldered: {_some(near)}",
                        refs=near[:12],
                        nets=[rail.net],
                    )
                )
            self.add(
                "resistance", rail.net, f"{rail.net} to {rail.ground}",
                "Power off and everything unplugged. "
                + ("First check with a meter for high voltage that the capacitors are empty. " if rail.net in self.bad else "")
                + "Wait until the reading is still. Near 0 Ω means a short.",
                "circuit" if known is not None else "unknown", why=why, places=[red] if red else [],
                black=self.spot(rail.ground, red), expect=expect, look=look, danger=rail.net in self.bad,
            )  # fmt: skip

    def power(self) -> None:
        entries: dict[tuple[str, str], list[Rail]] = defaultdict(list)
        for rail in self.w.rails:
            if rail.entry:
                entries[rail.entry[0].ref, rail.entry[1].number].append(rail)
        if self.bad:
            refs = sorted({p.ref for n in self.bad for p, _ in self.c.on(n)})
            self.add(
                "power", "danger", "Do not switch on without help",
                "This board has voltages that can kill. No step here tells you how to work on them safely. Have "
                "someone with that training switch it on, behind an isolating transformer and a fuse.",
                "circuit", danger=True, why=f"Dangerous nets: {_some(sorted(self.bad))}. Parts on them: {_some(refs)}.",
            )  # fmt: skip
        if not entries:
            self.add(
                "power", "unknown", "Where the power comes in",
                "The circuit does not show it: no connector or battery leads to a supply.", "unknown",
            )  # fmt: skip
        for (ref, number), rails in entries.items():
            part = self.design.part(ref)
            pin = part.pin(number)
            net = self.c.net(part, pin)
            # No bench supply belongs on mains or on a high voltage.
            if net in self.bad:
                continue
            first = min(rails, key=lambda r: r.depth)
            level = self.w.level(net)
            why, known = "", "circuit"
            if level is None:
                level, why = next(
                    (
                        (r.volts, f"{r.net}: {r.why}")
                        for r in rails
                        if r.volts and not any(isinstance(x, Feed) or x.drop for x in r.path)
                    ),
                    (None, ""),
                )
            else:
                found = self.w.rail(net)
                why = found.why if found else ""
            accepts = self._window(first.net) or (self._window(net) if net != first.net else None)
            low = next((p for p in part.pins if self.w.low(self.c.net(part, p))), None)
            usb = re.search(r"USB", f"{part.value} {part.lib_id} {part.footprint}", re.IGNORECASE)
            battery = self.c.kind(part) == "BT"
            said = []
            if usb:
                said.append(
                    f"Feed {ref} through a USB meter or a supply with a current limit, not straight from a computer."
                )
            elif battery:
                said.append(
                    f"Leave the battery out of {ref}. Clip a supply with a current limit to its contacts instead."
                )
            else:
                said.append(f"Connect a supply with a current limit to {ref}.")
            said.append(
                f"Plus goes to pin {number} ({net})"
                + (
                    f", minus to pin {low.number} ({self.c.net(part, low)})."
                    if low
                    else ". Where minus goes is not known."
                )
            )
            if level is not None:
                said.append(f"Set {volts(level)}.")
            elif accepts:
                said.append(
                    f"The voltage is not known. The parts on it accept {_range(*accepts[:2])}."
                )
                why, known = accepts[3], "datasheet"
            else:
                said.append("The voltage is not known from the circuit.")
                known = "unknown"
            fuses = [x for x in first.path if isinstance(x, Link) and x.what == "fuse"]
            rating = next(
                (
                    m[0]
                    for x in fuses
                    if (m := re.search(r"\d+(?:\.\d+)?\s?m?A\b", self.design.part(x.ref).value))
                ),
                None,
            )
            said.append(
                "The current that this board needs is not known: start the limit as low as the supply goes and raise it slowly. "
                "If the voltage drops at once, switch off and look for a short."
                + (f" Stay below the {rating} of fuse {fuses[0].ref}." if rating else "")
            )
            held = [x.says() for x in first.path if isinstance(x, Link) and x.closed is not True]
            if held:
                said.append(f"On the way: {', '.join(held)}.")
            places = [self.place(part, pin, "plus")] + (
                [self.place(part, low, "minus")] if low else []
            )
            self.add(
                "power", f"{ref}.{number}", f"Power at {ref}" + (f" ({part.value})" if part.value else ""), " ".join(said), known,
                why=f"Voltage from: {why}." if why else "", cites=accepts[2] if accepts and known == "datasheet" else [],
                places=places, danger=net in self.bad,
            )  # fmt: skip
        if len(entries) > 1:
            said = _some(
                [
                    f"{r} ({self.c.net(self.design.part(r), self.design.part(r).pin(n))})"
                    for r, n in entries
                ]
            )
            self.add(
                "power", "several", "More than one way in",
                f"Power can come in at {said}. The circuit does not show whether the board needs them all. Start with "
                "one, and never feed the same net from two sides.",
                "circuit",
            )  # fmt: skip
        modules = [
            p.ref
            for p in self.c.parts
            if family_of(self.c, p) in {"xiao", "arduino"}
            or (p.lib_id or "").startswith(("MCU_Module", "RF_Module"))
            and family_of(self.c, p)
        ]
        if modules:
            self.add(
                "power", "module", f"Power through {_some(modules)}",
                "A module can have a USB plug of its own that feeds this board too. Do not connect it and another supply at the same time.",
                "unknown", why="The circuit does not show what is on the module.",
            )  # fmt: skip

    def _window(self, net: str | None) -> tuple[float | None, float | None, list[Cite], str] | None:
        """The voltage that every part with a datasheet accepts on this net."""
        low, high, cites, said = None, None, [], []
        for part, pin in self.c.on(net):
            if part.ref not in self.facts or self.c.kind(part) not in {"U", "Q"}:
                continue
            rows = [
                x
                for x in _limits(self.c, part, pin, "recommended")
                if _SUPPLY_PARAMETER.search(x[0].parameter)
            ]
            if not rows or not (names.is_power_pin(self.c.pin_name(part, pin)) or rows[0][0].pin):
                continue
            bottom, top = min(x[1] for x in rows), max(x[2] for x in rows)
            if bottom > -1e8 and bottom > 0:
                low = bottom if low is None else max(low, bottom)
            if top < 1e8:
                high = top if high is None else min(high, top)
            if bottom > -1e8 or top < 1e8:
                said.append(part.ref)
                cites += [x[0].cite for x in rows if x[0].cite]
        if low is None and high is None or (low is not None and high is not None and low > high):
            return None
        page = next((x.page for x in cites if x.page), None)
        why = f"operating range in the datasheet of {_some(said)}" + (
            f", page {page}" if page else ""
        )
        return low, high, cites, why

    def _accuracy(self, rail: Rail) -> tuple[float, float, Cite | None, str] | None:
        """The output range that a regulator's datasheet promises for this voltage."""
        for feed in rail.feeds:
            sheet = self.facts.get(feed.ref)
            for limit in sheet.limits if sheet else []:
                if not re.search(r"output voltage", limit.parameter, re.IGNORECASE) or re.search(
                    r"range|dropout|adjust", limit.parameter, re.IGNORECASE
                ):
                    continue
                low, high = (values.in_unit(v, limit.unit, "V") for v in (limit.min, limit.max))
                if (
                    rail.volts
                    and low
                    and high
                    and 0.9 * rail.volts < low <= rail.volts <= high < 1.1 * rail.volts
                ):
                    page = f", page {limit.cite.page}" if limit.cite and limit.cite.page else ""
                    return (
                        low,
                        high,
                        limit.cite,
                        f"output voltage in the datasheet of {feed.ref}{page}",
                    )
        return None

    def supplies(self) -> None:
        for rail in self.w.rails:
            red = self.spot(rail.net)
            black = self.spot(rail.ground, red) if rail.ground else None
            cites: list[Cite] = []
            known = "circuit" if rail.volts is not None else "unknown"
            why, notes = "", []
            expect = Expect(unit="V", value=rail.volts, value_from=rail.why)
            if rail.volts is not None:
                why = f"{volts(rail.volts)} from: {rail.why}."
                if rail.datasheet:
                    known = "datasheet"
            exact, window = self._accuracy(rail), self._window(rail.net)
            if exact:
                expect.low, expect.high, expect.range_from = exact[0], exact[1], exact[3]
                cites += [exact[2]] if exact[2] else []
            elif window:
                expect.low, expect.high, expect.range_from = window[0], window[1], window[3]
                cites += window[2]
                if known == "unknown":
                    known = "datasheet"
            if expect.range_from:
                why += f" Allowed: {_range(expect.low, expect.high)} from: {expect.range_from}."
            elif rail.volts is not None:
                why += " No tolerance is known."
            else:
                why = rail.doubt or (
                    "Neither the net name, a regulator nor a datasheet states a voltage."
                )
            for feed in rail.feeds:
                if feed.volts and rail.volts and abs(feed.volts - rail.volts) > 0.03 * rail.volts:
                    notes.append(
                        f"The net name says {volts(rail.volts)}, but {feed.reason}. Find out which is right first."
                    )
                    known = "unknown"
            for link in [x for x in rail.path if isinstance(x, Link)]:
                if link.closed is False:
                    notes.append(
                        f"Jumper {link.ref} is open as drawn, so this stays at 0 V until it is closed."
                    )
                if link.drop and rail.path and rail.path[0] is link:
                    notes.append(
                        f"It comes through diode {link.ref}, which takes some of the voltage."
                    )
            source = next((x for x in rail.feeds), None)
            if source:
                notes.append(f"Made by {source.ref} from {source.source}.")
            danger = rail.net in self.bad
            if danger:
                do = "Do not measure this without training and probes made for it."
            else:
                do = "Black probe on ground, red probe on the place shown."
            if not rail.ground:
                notes.append("Which ground belongs to it is not known.")
            self.add(
                "supplies", rail.net, f"{rail.net}", " ".join([do, *notes]), known, why=why, cites=_once(cites),
                places=[red] if red else [], black=black, expect=expect, look=self._supply_look(rail), danger=danger,
            )  # fmt: skip

    def _supply_look(self, rail: Rail) -> list[Look]:
        found = []
        for step in rail.path:
            if isinstance(step, Feed):
                part = self.design.part(step.ref)
                found.append(
                    Look(
                        when="low",
                        text=f"The input {step.source} of {step.ref}",
                        refs=[step.ref],
                        nets=[step.source],
                    )
                )
                for pin in part.pins:
                    kind = control_kind(self.c.pin_name(part, pin))
                    if kind and kind[0] in {"enable", "shutdown"}:
                        on = self.c.net(part, pin)
                        found.append(
                            Look(
                                when="low",
                                text=f"{pin.name} of {step.ref}, pin {pin.number}, on {on or 'no net'}",
                                refs=[step.ref],
                                nets=[on] if on else [],
                            )
                        )
            else:
                far = step.a if step.b == rail.net else step.b
                found.append(
                    Look(
                        when="low",
                        text=f"The {step.says()}, and {far} behind it",
                        refs=[step.ref],
                        nets=[step.a, step.b],
                    )
                )
        if not rail.path:
            for part, far in self.c.neighbours(rail.net, "R"):
                if self.w.rail(far):
                    found.append(
                        Look(
                            when="low",
                            text=f"The resistor {part.ref}, and {far} behind it",
                            refs=[part.ref],
                            nets=[far],
                        )
                    )
        pairs, refs = self._bridged(rail.net)
        if pairs:
            found.append(
                Look(
                    when="low",
                    text=f"Solder between {'; '.join(pairs)}",
                    refs=refs,
                    nets=[rail.net],
                )
            )
        loads = [
            p.ref
            for p, _ in self.c.on(rail.net)
            if self.c.kind(p) in {"U", "D", "Q"} and p.ref not in {f.ref for f in rail.feeds}
        ]
        if loads:
            found.append(
                Look(
                    when="low",
                    text=f"A part that pulls it down: {_some(loads)}",
                    refs=loads[:12],
                    nets=[rail.net],
                )
            )
        for feed in rail.feeds:
            part = self.design.part(feed.ref)
            for pin in part.pins:
                on = self.c.net(part, pin)
                if names.is_ground_pin(self.c.pin_name(part, pin)):
                    found.append(
                        Look(
                            when="high",
                            text=f"The ground pin {pin.number} of {feed.ref}: is it soldered?",
                            refs=[feed.ref],
                            nets=[on] if on else [],
                        )
                    )
                    break
            for pin in part.pins:
                if self.c.pin_tokens(part, pin) & {"FB", "ADJ", "VFB", "FEEDBACK"} and (
                    on := self.c.net(part, pin)
                ):
                    legs = [p.ref for p, _ in self.c.neighbours(on, "R")]
                    found.append(
                        Look(
                            when="high",
                            text=f"The divider at {pin.name} of {feed.ref}: {_some(legs)}",
                            refs=[feed.ref, *legs],
                            nets=[on],
                        )
                    )
        higher = [
            (a, b)
            for _, a, b in self.bridges
            if rail.net in (a.net, b.net)
            and (self.w.level(b.net if a.net == rail.net else a.net) or 0) > (rail.volts or 1e9)
        ][:3]
        if higher:
            text = "; ".join(
                f"{a.ref} pin {a.number} and {b.ref} pin {b.number}" for a, b in higher
            )
            found.append(
                Look(
                    when="high",
                    text=f"Solder to a higher supply: {text}",
                    refs=[r for a, b in higher for r in (a.ref, b.ref)],
                    nets=sorted({n for a, b in higher for n in (a.net, b.net) if n}),
                )
            )
        if not any(x.when == "high" for x in found):
            what = f"what feeds it at {rail.entry[0].ref}" if rail.entry else "what feeds it"
            found.append(
                Look(
                    when="high",
                    text=f"The supply itself: {what}",
                    refs=[rail.entry[0].ref] if rail.entry else [],
                    nets=[rail.net],
                )
            )
        return found

    def control(self) -> None:
        for part in sorted(
            self.c.of_kind("U"), key=lambda p: (family_of(self.c, p) is None, p.ref)
        ):
            seen = set()
            leads = family_of(self.c, part) is not None
            for pin in part.pins:
                kind = control_of(self.c.pin_name(part, pin))
                net = self.c.net(part, pin)
                if not kind and leads and net and not names.is_auto(net):
                    by_net = control_kind(names.leaf(net))
                    kind = by_net if by_net and by_net[0] in {"reset", "boot"} else None
                shared = net and not self.w.low(net) and not self.w.rail(net)
                if shared and net in self.controlled:
                    continue
                if not kind or kind[0] not in _CONTROL or net in seen and net:
                    continue
                if names.is_power_pin(pin.name) or net is None and kind[0] == "output_enable":
                    continue
                seen.add(net)
                if shared:
                    self.controlled.add(net)
                self._control_step(part, pin, kind, net)
        for part in self.c.of_kind("X"):
            self._crystal(part)
        for part in self.c.of_kind("U"):
            if re.search(
                r"^Oscillator|\bXO\d|OSCILLATOR", f"{part.lib_id or ''} {part.value}", re.IGNORECASE
            ):
                out = next(
                    (
                        p
                        for p in part.pins
                        if self.c.pin_tokens(part, p) & {"OUT", "OUTPUT"} and self.c.net(part, p)
                    ),
                    None,
                )
                if out:
                    self._clock(part, out, f"{part.ref} makes this clock by itself.")

    def _control_step(self, part: Part, pin: Pin, kind: tuple, net: str | None) -> None:
        what, active = _SPOKEN[kind[0]], kind[1]
        title = f"{part.ref} {pin.name} ({what})"
        slug = f"{part.ref}.{pin.number}"
        asked = [
            f
            for f in (self.facts[part.ref].requirements if part.ref in self.facts else [])
            if f.number == pin.number and f.requirement and f.cite
        ]
        cites = [f.cite for f in asked]
        extra = f' The datasheet says: "{asked[0].requirement[:200]}"' if asked else ""
        if net is None:
            self.add(
                "control", slug, title, f"The pin is not connected on this board.{extra}",
                "datasheet" if asked else "unknown", why="" if asked else "What an open pin does here is not known.",
                cites=cites, places=[self.place(part, pin)],
            )  # fmt: skip
            return
        spot = self.spot(net)
        ground = self.c.ground_net(part) or next(
            (n for p in part.pins if self.w.low(n := self.c.net(part, p))), None
        )
        expect, why, known = None, "", "unknown"
        level = self.w.level(net)
        straps = self.w.straps(net)
        ups = [(p, far) for p, far in straps if not self.w.low(far)]
        downs = [(p, far) for p, far in straps if self.w.low(far)]
        tied = self.w.low(net) or self.w.rail(net) is not None
        if tied:
            known = "circuit" if level is not None else "unknown"
            why = f"It is tied to {net}."
            spot = self.place(part, pin)
        elif ups and not downs:
            level = self.w.level(ups[0][1])
            why = f"{ups[0][0].ref} pulls it up to {ups[0][1]}."
            known = "circuit" if level is not None else "unknown"
        elif downs and not ups:
            level, known = 0.0, "circuit"
            why = f"{downs[0][0].ref} pulls it down to {downs[0][1]}."
        elif ups and downs:
            top, bottom = (values.resistance(x[0][0].value) for x in (ups, downs))
            high = self.w.level(ups[0][1])
            if top and bottom and high is not None:
                level, known = high * bottom / (top + bottom), "circuit"
            why = f"{ups[0][0].ref} and {downs[0][0].ref} divide {ups[0][1]}."
        if level is None and not why:
            why = "No resistor sets a level. A chip, a button or an inner pull resistor does."
        elif level is None:
            why += " Its voltage is not known."
        if level is not None:
            expect = Expect(unit="V", value=level, value_from=why.rstrip("."))
        others = [(p, q) for p, q in self.c.on(net) if p.ref != part.ref and not tied]
        said = []
        for other, _ in others:
            if self.c.kind(other) == "SW":
                far = {self.c.net(other, p) for p in other.pins} - {None, net}
                said += [f"Hold {other.ref}: it goes to {n}." for n in sorted(far)]
        chips = [f"{p.ref} pin {q.number}" for p, q in others if self.c.kind(p) in {"U", "Q"}]
        plugs = [f"{p.ref} pin {q.number}" for p, q in others if self.c.kind(p) == "J"]
        if chips:
            said.append(f"{_some(chips)} can change it.")
        if plugs:
            said.append(f"It also goes to {_some(plugs)}.")
        if active:
            said.append(f"The {what} is active when the pin is {active}.")
        lows = (
            [
                Look(
                    when="low",
                    text=f"What pulls {net} down: {_some([p.ref for p, _ in others])}",
                    refs=[p.ref for p, _ in others][:12],
                    nets=[net],
                )
            ]
            if others
            else [
                Look(
                    when="low",
                    text=f"The joint of pin {pin.number}, and {net} itself",
                    refs=[part.ref],
                    nets=[net],
                )
            ]
        )
        highs = (
            [
                Look(
                    when="high",
                    text=f"What pulls {net} up: {_some([p.ref for p, _ in others])}",
                    refs=[p.ref for p, _ in others][:12],
                    nets=[net],
                )
            ]
            if others
            else []
        )
        self.add(
            "control", slug, title, " ".join(["Measure against ground.", *said]) + extra, known, why=why, cites=cites,
            places=[spot] if spot else [], black=self.spot(ground, spot) if ground else None, expect=expect, look=lows + highs, danger=net in self.bad,
        )  # fmt: skip

    def _crystal(self, part: Part) -> None:
        ends = []
        for pin in part.pins:
            net = self.c.net(part, pin)
            if net and not self.w.low(net):
                ends += [
                    (p, q) for n in sorted(self.c.joined(net, 5000)) for p, q in self.c.chips(n)
                ]
        if not ends:
            self.add(
                "control",
                part.ref,
                f"Crystal {part.ref}",
                "It is not joined to any chip.",
                "circuit",
                places=[self.place(part, part.pins[0])],
            )
            return
        out = next(
            (
                (p, q)
                for p, q in ends
                if re.search(
                    r"XTAL2|XO(?:UT)?\b|OSC\w*OUT|PH1|PF1|XTAL_?N|\bX2\b",
                    f"{q.name} {' '.join(self.c.functions(p).pins.get(q.number, []))}",
                    re.IGNORECASE,
                )
            ),
            ends[-1],
        )
        self._clock(
            part,
            out[1],
            f"{part.ref} hangs on {_some([f'{p.ref} pin {q.number}' for p, q in ends])}. The probe itself can stop it, and the firmware may have to start it.",
            out[0],
        )

    def _clock(self, part: Part, pin: Pin, text: str, chip: Part | None = None) -> None:
        match = _FREQUENCY.search(f"{part.value} {part.mpn or ''}")
        mega = float(match[1]) * (1e-3 if match[2] == "k" else 1) if match else None
        expect = (
            Expect(unit="MHz", value=mega, value_from=f"the value of {part.ref}") if mega else None
        )
        why = (
            f"{mega:g} MHz from: the value of {part.ref}."
            if mega
            else f"The value of {part.ref} states no frequency."
        )
        look = [
            Look(when=w, text=f"{part.ref} and what is around it", refs=[part.ref])
            for w in ("low", "high")
        ]
        self.add(
            "control", part.ref, f"Clock from {part.ref}", f"Use a scope with a 10x probe. {text}",
            "circuit" if mega else "unknown", why=why, places=[self.place(chip or part, pin)], expect=expect, look=look,
        )  # fmt: skip

    def program(self) -> None:
        found = False
        chips = [p for p in self.c.parts if family_of(self.c, p)]
        for part in self.c.of_kind("J"):
            rows, kinds = [], set()
            for pin in part.pins:
                net = self.c.net(part, pin)
                role = (
                    role_of(self.c, net)
                    if net and not self.w.low(net) and not self.w.rail(net)
                    else None
                )
                if role:
                    kinds.add(role.kind)
                rows.append((pin, net, role))
            swd = {"SWDIO", "SWCLK"} <= kinds
            jtag = {"TMS", "TCK", "TDI", "TDO"} <= kinds
            isp = {"MOSI", "MISO", "SCK", "RESET"} <= kinds and len(part.pins) in {6, 10}
            uart = {"TX", "RX"} <= kinds
            usb = {"D+", "D-"} <= kinds
            updi = "UPDI" in kinds
            what = (
                "SWD"
                if swd
                else "JTAG"
                if jtag
                else "ISP"
                if isp
                else "UPDI"
                if updi
                else "serial port"
                if uart
                else "USB"
                if usb
                else None
            )
            if not what or not (chips or swd or jtag):
                continue
            found = True
            places, said = [], []
            for pin, net, role in rows:
                if net is None:
                    continue
                ends = (
                    [
                        f"{p.ref} pin {q.number}"
                        for n in sorted(self.c.joined(net, 1000))
                        for p, q in self.c.chips(n)
                    ]
                    if role
                    else []
                )
                note = (
                    role.kind
                    if role
                    else "ground"
                    if self.w.low(net)
                    else "supply"
                    if self.w.rail(net)
                    else ""
                )
                places.append(
                    self.place(
                        part,
                        pin,
                        " ".join(x for x in (note, f"to {_some(ends)}" if ends else "") if x),
                    )
                )
            said.append(
                f"Connect the {'programmer' if what in {'SWD', 'JTAG', 'ISP', 'UPDI'} else 'computer'} pin by pin, by signal name and not by position."
            )
            if uart:
                said.append(
                    "TX and RX are named from the controller: its TX goes to the RX of the adapter."
                )
            rail = next((self.w.rail(n) for _, n, _ in rows if self.w.rail(n)), None)
            if rail:
                level = (
                    volts(rail.volts) if rail.volts is not None else "a voltage that is not known"
                )
                said.append(
                    f"The supply pin carries {rail.net}, {level}. Do not feed the board from both sides."
                )
            unsure = [r for _, _, r in rows if r and not r.sure]
            why = (
                "By " + "; ".join(sorted({r.why for r in unsure})[:4]) + "."
                if unsure
                else "By the pins of the chip."
            )
            self.add(
                "program",
                part.ref,
                f"{what} at {part.ref}" + (f" ({part.value})" if part.value else ""),
                " ".join(said),
                "circuit",
                why=why,
                places=places,
            )
        for chip in chips:
            if not found:
                self.add(
                    "program", chip.ref, f"Programming {chip.ref}",
                    f"No connector on this board carries the programming signals of {chip.ref}. If it is a module, it may have a plug of its own.",
                    "unknown", places=[self.place(chip)],
                )  # fmt: skip

    def signals(self) -> None:
        roles = {}
        for net in self.c.net_names:
            if self.w.low(net) or self.w.rail(net) or self.w.ac(net) or len(self.c.on(net)) < 2:
                continue
            if role := role_of(self.c, net):
                roles[net] = role
        for net, role in sorted(roles.items()):
            if role.kind in {"SDA", "SCL"}:
                self._i2c(net, role.kind)
        done = {n for n, r in roles.items() if r.kind in {"SDA", "SCL"}}
        self._can({n: r.kind for n, r in roles.items() if r.kind in {"CANH", "CANL"}})
        spi = {n: r for n, r in roles.items() if r.kind in {"MOSI", "MISO", "SCK", "CS"}}
        if {"SCK"} <= {r.kind for r in spi.values()} and len(spi) > 1:
            places = []
            for net, role in sorted(spi.items(), key=lambda x: (x[1].kind, x[0])):
                spot = self.spot(net)
                if spot and any(self.c.kind(p) in {"U", "J"} for p, _ in self.c.on(net)):
                    ends = [
                        f"{p.ref} pin {q.number}"
                        for p, q in self.c.on(net)
                        if self.c.kind(p) in {"U", "J"}
                    ]
                    spot.note = f"{role.kind}, joins {_some(ends)}"
                    places.append(spot)
            self.add(
                "signals",
                "spi",
                "SPI",
                "Watch the clock and select lines with a scope while the firmware talks.",
                "circuit",
                why="What the lines show depends on the firmware.",
                places=places,
            )
        for net, role in sorted(roles.items()):
            if role.kind in {"TX", "RX"}:
                ends = [
                    f"{p.ref} pin {q.number}"
                    for p, q in self.c.on(net)
                    if self.c.kind(p) in {"U", "J"}
                ]
                spot = self.spot(net)
                chips = [p for p, _ in self.c.on(net) if family_of(self.c, p)]
                who = "the controller" if chips or not role.sure else role.why.split()[0]
                way = "sent" if role.kind == "TX" else "received"
                self.add(
                    "signals", net, f"{net} (serial, {way} by {who})", f"Joins {_some(ends)}. A serial line rests high and drops for each bit.",
                    "circuit", why=f"Direction by {role.why}.", places=[spot] if spot else [],
                )  # fmt: skip
        self._lights()
        self._outputs(done | set(spi))

    def _i2c(self, net: str, kind: str) -> None:
        near = sorted(self.c.joined(net, 1000))
        ups = [
            (p, far)
            for n in near
            for p, far in self.w.straps(n)
            if not self.w.low(far) and (values.resistance(p.value) or 0) > 200
        ]
        ends = [
            f"{p.ref} pin {q.number}"
            for n in near
            for p, q in self.c.on(n)
            if self.c.kind(p) in {"U", "J"}
        ]
        spot = self.spot(net)
        others = [p.ref for p, _ in self.c.on(net)]
        expect, known = None, "unknown"
        if ups:
            level = self.w.level(ups[0][1])
            why = f"{ups[0][0].ref} ({ups[0][0].value}) pulls it up to {ups[0][1]}."
            if level is not None:
                expect, known = Expect(unit="V", value=level, value_from=why.rstrip(".")), "circuit"
            else:
                why += " Its voltage is not known."
        else:
            why = "No pull-up resistor is on this board. A module or the controller must bring it, or the line does not work."
        ground = next((r.ground for r in self.w.rails if r.ground), None)
        self.add(
            "signals", net, f"{net} (I2C {kind})", f"Measure while the bus rests. Joins {_some(ends)}.", known, why=why,
            places=[spot] if spot else [], black=self.spot(ground, spot) if ground else None, expect=expect,
            look=[Look(when="low", text=f"A missing pull-up, or a part that holds the line: {_some(others)}", refs=others[:12], nets=[net]),
                  Look(when="high", text=f"A pull-up to a higher supply: {_some(others)}", refs=others[:12], nets=[net])],
        )  # fmt: skip

    def _can(self, nets: dict[str, str]) -> None:
        for high in sorted(n for n, k in nets.items() if k == "CANH"):
            leaf = names.leaf(high).upper()
            low = next(
                (
                    n
                    for n, k in nets.items()
                    if k == "CANL" and names.leaf(n).upper().replace("CANL", "CANH") == leaf
                ),
                None,
            )
            if not low:
                continue
            across = self.w.ohms(high, low)
            red, black = self.spot(high), self.spot(low)
            title = f"CAN bus {high} and {low}"
            if across is None:
                self.add(
                    "signals", high, title, "Measure the resistance between the two lines, power off.", "circuit",
                    why="No fitted resistor joins the two lines as drawn, so the end of the bus must be somewhere else, or behind an open jumper.",
                    places=[red] if red else [], black=black, expect=Expect(unit="Ω"),
                )  # fmt: skip
            else:
                refs = sorted({p.ref for n in (high, low) for p, _ in self.c.neighbours(n, "R")})
                self.add(
                    "signals", high, title, "Measure the resistance between the two lines, power off and cable unplugged.", "circuit",
                    why=f"The resistors on the board alone make {ohms(across)}: {_some(refs)}.", places=[red] if red else [], black=black,
                    expect=Expect(unit="Ω", high=across, range_from="the resistors on the board"),
                    look=[Look(when=w, text=f"The resistors between the lines: {_some(refs)}", refs=refs, nets=[high, low]) for w in ("low", "high")],
                )  # fmt: skip

    def _far(self, net: str, own: str) -> list[tuple[str, str]]:
        """The net and those behind one resistor, with the resistor."""
        return [
            (net, ""),
            *((far, p.ref) for p, far in self.c.neighbours(net, "R") if p.ref != own),
        ]

    def _lights(self) -> None:
        for part in self.c.of_kind("D"):
            ends = self.w.diode(part)
            if not ends or len(part.pins) != 2 or not _is_led(part):
                continue
            anode, cathode = ends
            rails: dict[str, str | None] = {}
            drives: list[tuple[str, str]] = []
            for side, net in (("anode", anode), ("cathode", cathode)):
                for reached, _ in self._far(net, part.ref):
                    if self.w.low(reached):
                        rails[side] = "low"
                    elif self.w.rail(reached):
                        rails.setdefault(side, reached)
                    else:
                        drives += [
                            (side, _pin(p, q))
                            for p, q in self.c.on(reached)
                            if self.c.kind(p) in {"U", "J", "Q"}
                        ]
            pin = next(p for p in part.pins if self.c.net(part, p) == anode)
            known, danger = "circuit", False
            if rails.get("anode") == "low" and rails.get("cathode") not in (None, "low"):
                say, danger = (
                    f"It cannot light: its anode is on ground and its cathode on {rails['cathode']}. It is the wrong way round.",
                    True,
                )
            elif rails.get("cathode") == "low" and rails.get("anode") not in (None, "low"):
                say = f"It lights as soon as {rails['anode']} is there."
            elif rails.get("cathode") == "low" and drives:
                say = f"It lights when {_some([d for s, d in drives if s == 'anode'])} is high."
            elif rails.get("anode") not in (None, "low") and drives:
                say = f"It lights when {_some([d for s, d in drives if s == 'cathode'])} is low."
            elif rails.get("anode") == "low" and drives:
                say, danger = (
                    f"Its anode is on ground, so it can only light if {_some([d for _, d in drives])} goes below ground. It looks the wrong way round.",
                    True,
                )
            else:
                say, known = "What switches it cannot be told from the circuit.", "unknown"
            self.add(
                "signals",
                f"led:{part.ref}",
                f"LED {part.ref}" + (f" ({part.value})" if part.value else ""),
                say,
                known,
                places=[self.place(part, pin)],
                danger=danger,
            )

    def _outputs(self, skip: set[str]) -> None:
        shown = {s.places[0].ref for s in self.steps if s.group == "program" and s.places}
        for part in self.c.of_kind("J"):
            if part.ref in shown:
                continue
            places = []
            for pin in part.pins:
                net = self.c.net(part, pin)
                if not net or net in skip or self.w.low(net) or self.w.rail(net) or self.w.ac(net):
                    continue
                role = role_of(self.c, net)
                if role and role.kind in {"SDA", "SCL", "CANH", "CANL", "TX", "RX"}:
                    continue
                ends = []
                for reached, by in self._far(net, part.ref):
                    if reached != net and (self.w.low(reached) or self.w.rail(reached)):
                        continue
                    ends += [f"{p.ref} pin {q.number}" + (f" ({q.name})" if q.name.strip("~") and not q.name.startswith("Pin_") else "") + (f" through {by}" if by else "")
                             for p, q in self.c.on(reached) if p.ref != part.ref and p.ref != by and self.c.kind(p) not in {"R", "C", "TP"}]  # fmt: skip
                rest = [p.ref for p, _ in self.c.on(net) if p.ref != part.ref]
                note = (
                    f"to {_some(ends)}"
                    if ends
                    else f"to {_some(rest)}, and no chip"
                    if rest
                    else "to nothing else"
                )
                places.append(self.place(part, pin, note))
            if places:
                self.add(
                    "signals", f"plug:{part.ref}", f"Signals at {part.ref}" + (f" ({part.value})" if part.value else ""),
                    "Test each line with the firmware that drives or reads it.", "circuit",
                    why="The circuit shows what is joined, not which level to expect.", places=places,
                )  # fmt: skip


def _pin(part: Part, pin: Pin) -> str:
    name = pin.name.strip("~")
    more = f" ({name})" if name and name != pin.number and not name.startswith("Pin_") else ""
    return f"{part.ref} pin {pin.number}{more}"


def _common(a: Pad, b: Pad) -> str | None:
    one, two = geometry.side_of(a), geometry.side_of(b)
    return two if one == "both" else one


def _some(items: list[str], most: int = 6) -> str:
    seen = list(dict.fromkeys(items))
    if not seen:
        return "nothing"
    more = f" and {len(seen) - most} more" if len(seen) > most else ""
    return ", ".join(seen[:most]) + more


def _range(low: float | None, high: float | None) -> str:
    if low is None:
        return f"up to {volts(high)}"
    if high is None:
        return f"at least {volts(low)}"
    return f"{low:.4g} to {high:.4g} V"


def _once(cites: list[Cite]) -> list[Cite]:
    return list({(c.source, c.page, c.quote): c for c in cites}.values())[:6]


def digest(design: Design) -> str:
    """Changes when a part, pin, net or pad does, so that old readings can be told apart."""
    parts = [(p.ref, p.value, p.dnp, [(q.number, q.net) for q in p.pins]) for p in design.parts]
    pads = [(p.ref, p.number, p.net, p.x, p.y) for p in design.board.pads] if design.board else []
    return hashlib.sha256(repr((parts, pads)).encode()).hexdigest()[:16]


def make_sheet(design: Design, facts: dict[str, PartFacts]) -> Sheet:
    maker = Maker(design, facts)
    maker.look()
    maker.resistance()
    maker.power()
    maker.supplies()
    maker.control()
    maker.program()
    maker.signals()
    missing = []
    if not design.board:
        missing.append("There is no board file, so no step can show where a pad is.")
    left = [p.ref for p in design.parts if p.dnp]
    if left:
        missing.append(f"Marked as not fitted, and left out: {_some(left, 20)}.")
    unread = [p.ref for p in maker.c.of_kind("U") if p.ref not in facts]
    if unread:
        missing.append(
            f"No datasheet was read for {_some(unread, 20)}. Their limits are not used here."
        )
    odd = [p.ref for p in maker.c.parts if maker.c.kind(p) == "?"]
    if odd:
        missing.append(f"Not known what these parts are: {_some(odd, 20)}.")
    if not maker.w.rails:
        missing.append("No supply was recognised, so voltages cannot be given.")
    return Sheet(
        name=design.name, digest=digest(design), hazards=hazards(maker.w), steps=maker.steps,
        controllers=controllers(maker.c), missing=missing,
    )  # fmt: skip


__all__ = ["Maker", "digest", "make_sheet", "ohms", "volts"]
