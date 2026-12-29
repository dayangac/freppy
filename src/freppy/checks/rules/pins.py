from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterator
from statistics import median

from ...models import EditOp, Fix, Pad, Part, Pin, PinFact
from .. import names
from ..circuit import Circuit, at
from ..registry import Hit, rule

_FLOAT_OK = re.compile(
    r"(?:may|can|could|should|must)\s+(?:also\s+)?be\s+(?:left\s+)?(?:float|open|unconnected|nc\b)"
    r"|(?:leave|left)\s+(?:it\s+|this pin\s+)?(?:float\w*|open|unconnected)\s+(?:if|when|for)"
    r"|(?:if|when)\s+(?:not used|unused)[^.]*(?:float|open|unconnected)"
    r"|\bor\s+(?:be\s+)?(?:leave|left)\s+(?:it\s+)?(?:float|open|unconnected)"
    r"|\bdefaults?\s+(?:to\s+)?(?:an?\s+)?(?:weak\s+|internal\s+)*pull"
    r"|\bpull-?\s?(?:up|down)(?:\s+resistor)?\s+(?:by default|enabled)"
    r"|\bnot a must\b"
    r"|internal(?:ly)?\s+(?:weak\s+)?pull|not required|optional",
    re.IGNORECASE,
)
# "if not used, it can be left floating" is permission, not a ban.
_NEVER_FLOAT = re.compile(
    r"(?:not|never|cannot|avoid)\b(?!\s+(?:used|needed|required|in use))"
    r"(?:(?!\b(?:can|may)\b)[^.;]){0,30}(?:float|open\b|unconnected)",
    re.IGNORECASE,
)
_NEEDS_LEVEL = re.compile(
    r"\bpull(?:ed|-|\s)?\s*(?:up|down|high|low)\b|\bpull-?(?:up|down)\b"
    r"|\b(?:tie|tied|connect|connected|drive|driven|held|hold)\b[^.;]{0,30}"
    r"\b(?:high|low|vdd|vcc|vin|vio|[ap]?gnd|ground)\b",
    re.IGNORECASE,
)
_SUPPLY_ROLE = re.compile(r"supply|\bpower\b|ground|\bgnd\b|input voltage", re.IGNORECASE)
_PULL_UP = re.compile(r"\bpull(?:ed)?[- ]?(?:up|high)\b", re.IGNORECASE)
_PULL_DOWN = re.compile(r"\bpull(?:ed)?[- ]?(?:down|low)\b", re.IGNORECASE)
_PINS_IN_NAME = re.compile(
    r"(?:SOIC|T?SSOP|HTSSOP|MSOP|VSSOP|V?QFN|DFN|WSON|[LT]QFP|SOT-23|SOT-353|SOT-363|DIP)"
    r"-(\d+)(?:-(\d+)(?!EP))?(?:-(\d+)EP)?(?![\d])"
)
_ALL_NEEDED = re.compile(
    r"\b(?:all|every|each|both)\b[^.;]{0,60}\b(?:must|shall|should|needs? to|required)\b",
    re.IGNORECASE,
)
_CAPACITOR = re.compile(r"capacitor|bypass|decoupl|\b\d+(?:\.\d+)?\s*[pnuµμ]F\b", re.IGNORECASE)


@rule("pin-pad-mismatch", "Symbol pin has no matching footprint pad", "error")
def pin_pad_mismatch(c: Circuit):
    unused: dict[tuple, list[Part]] = defaultdict(list)
    for part in c.all_parts:
        pads = {p.number for p in c.pads.get(part.ref, []) if p.number}
        numbers = {p.number for p in part.pins}
        # tscircuit numbers ports and pads in separate schemes, so no overlap proves nothing there.
        if not pads:
            yield from _beyond_package(c, part)
            continue
        if c.design.format != "kicad" and not pads & numbers:
            continue
        lost = [p for p in part.pins if p.number not in pads and c.net(part, p)]
        lost = [p for p in lost if len(c.on_with_dnp(c.net(part, p))) > 1]
        if c.kind(part) not in {"U", "Q"}:
            # A shell or cage is one piece of metal, whichever of its pads the net reaches.
            met = {(p.name, c.net(part, p)) for p in part.pins if p.number in pads and p.name}
            lost = [p for p in lost if (p.name, c.net(part, p)) not in met]
        if lost:
            listed = ", ".join(
                f"{p.number} ({name})" if (name := p.name.strip("~")) else p.number for p in lost
            )
            yield Hit(
                title=f"{part.ref} pin {listed} has no pad in its footprint",
                detail=(
                    f"The footprint {part.footprint or 'on the board'} has pads "
                    f"{', '.join(sorted(pads)[:16])}. The connection on {part.ref} pin "
                    f"{', '.join(p.number for p in lost)} cannot reach the board, so it will be "
                    "open on every unit."
                ),
                locations=[at(part, p, c.net(part, p)) for p in lost],
                evidence=[c.cite_part(part)],
                confidence=0.95,
            )
        if numbers and not lost and c.kind(part) in {"U", "Q"}:
            yield from _asked_pads(c, part, numbers)
            if thermal := _thermal_pad(c, part, numbers):
                unused[part.value, part.lib_id, part.footprint, thermal].append(part)
    for (*_, number), parts in unused.items():
        refs = ", ".join(p.ref for p in parts[:8])
        refs += f" and {len(parts) - 8} more" if len(parts) > 8 else ""
        yield Hit(
            title=f"{refs} footprint pad {number} has no symbol pin",
            detail="This is the large pad under the package, and it has no net. Most such parts "
            "want it on ground for heat, but not all; the datasheet says.",
            locations=[
                place for p in parts for place in (at(p), at(p).model_copy(update={"pin": number}))
            ],
            evidence=[c.cite_part(parts[0])],
            confidence=0.6,
            severity="info",
        )


def _asked_pads(c: Circuit, part: Part, numbers: set[str]) -> Iterator[Hit]:
    """Pads without symbol pin or net that the datasheet uses or that copper of a net touches.

    Any other extra pad is normal: mounting and shield pads, empty socket contacts, hidden pins.
    """
    sheet = c.facts.get(part.ref)
    listed = {f.number: f for f in sheet.pins if f.cite} if sheet else {}
    for pad in c.pads[part.ref]:
        if pad.net or not pad.number or pad.number in numbers:
            continue
        fact, touching = listed.get(pad.number), _touching(c, pad)
        used = fact and (names.is_power_pin(fact.name) or names.is_ground_pin(fact.name))
        if not used and not touching:
            continue
        yield Hit(
            title=f"{part.ref} footprint pad {pad.number} has no symbol pin",
            detail=f"The datasheet calls pin {pad.number} {fact.name}, but the symbol leaves it "
            "out, so nothing connects it."
            if used
            else f"The pad has no net, yet copper of {touching} ends on it. The symbol leaves this "
            "pin out, so nothing shows whether that connection is right.",
            locations=[at(part), at(part, net=touching).model_copy(update={"pin": pad.number})],
            evidence=[c.cite_part(part), *([fact.cite] if used else [])],
            confidence=0.8,
            severity="warning",
        )


def _touching(c: Circuit, pad: Pad) -> str | None:
    """The net of a track that ends inside the pad."""
    # The inner circle holds for any rotation.
    radius = min(pad.width, pad.height) / 2
    return next(
        (
            t.net
            for t in c.design.board.tracks
            if t.net and (t.layer in pad.layers or "*.Cu" in pad.layers)
            for x, y in ((t.x1, t.y1), (t.x2, t.y2))
            if math.hypot(x - pad.x, y - pad.y) <= radius
        ),
        None,
    )


_LEADLESS = re.compile(
    r"QFP?N|DFN|SON\b|SON-|\dEP|_EP|PowerPAD|MLF|LFCSP|HT?SSOP|HSOIC", re.IGNORECASE
)


def _thermal_pad(c: Circuit, part: Part, numbers: set[str]) -> str | None:
    """The unconnected pad under a package that usually has one."""
    if not _LEADLESS.search(part.footprint or ""):
        return None
    usual = [p.width * p.height for p in c.pads[part.ref] if p.number in numbers]
    sheet = c.facts.get(part.ref)
    known = {f.number for f in sheet.pins if f.cite} if sheet else set()
    return next(
        (
            p.number
            for p in c.pads[part.ref]
            if p.number.isdigit() and p.number not in numbers | known and not p.net
            if usual and p.width * p.height >= 2 * median(usual)
        ),
        None,
    )


def _beyond_package(c: Circuit, part: Part):
    """Without a board, the footprint name still says how many pads there are."""
    footprint = (part.footprint or "").rsplit(":", 1)[-1]
    if match := re.match(r"Pin(?:Header|Socket)_(\d+)x(\d+)_", footprint):
        count = int(match[1]) * int(match[2])
    elif match := _PINS_IN_NAME.match(footprint):
        # MSOP-12-16 numbers its pads up to 16 with some missing.
        count = max(int(match[1]), int(match[2] or 0)) + int(match[3] or 0)
        # Leadless parts often have an exposed pad the name leaves out.
        if not match[3] and re.match(r"V?QFN|DFN|WSON", footprint):
            count += 1
        if count < 5:
            return
    else:
        return
    lost = [p for p in part.pins if p.number.isdigit() and int(p.number) > count]
    lost = [p for p in lost if len(c.on_with_dnp(c.net(part, p))) > 1]
    if not lost:
        return
    listed = ", ".join(p.number for p in lost)
    yield Hit(
        title=f"{part.ref} uses pin {listed} but {footprint} has {count} pads",
        detail=(
            f"The symbol and the footprint are for different packages of {part.value or part.ref}. "
            f"Pin {listed} is wired in the schematic and will not exist on the board."
        ),
        locations=[at(part, p, c.net(part, p)) for p in lost],
        evidence=[c.cite_part(part)],
        confidence=0.85,
    )


@rule("power-pin-wrong-rail", "Supply or ground pin on the opposite rail", "error")
def power_pin_wrong_rail(c: Circuit):
    for part in c.parts:
        if c.kind(part) not in {"U", "J", "X"}:
            continue
        grounds, supplies = [], []
        for pin in part.pins:
            net, name = c.net(part, pin), c.pin_name(part, pin)
            if names.is_ground_pin(name) and c.is_positive(net):
                grounds.append(pin)
            elif _is_grounded_supply(c, part, pin):
                supplies.append(pin)
        wrong = grounds + supplies
        if not wrong:
            continue
        listed = ", ".join(
            f"pin {p.number} ({c.pin_name(part, p)}) on {c.net(part, p)}" for p in wrong
        )
        effect = "The part is powered backwards or shorts the rail." if grounds else ""
        facts = [f for p in wrong if (f := c.pin_fact(part, p))]
        yield Hit(
            title=f"{part.ref} has supply and ground mixed up: {listed}",
            detail=f"{effect or 'The part gets no supply.'} Each listed pin sits on the opposite "
            "kind of rail from the one its name calls for.",
            locations=[at(part, p, c.net(part, p)) for p in wrong],
            evidence=[
                *(c.cite_net(net) for net in sorted({c.net(part, p) for p in wrong})),
                *(f.cite for f in facts if f.cite),
            ],
            confidence=0.95 if len(facts) == len(wrong) else 0.9,
            fix=_rail_fix(c, part, grounds, supplies),
        )


def _is_grounded_supply(c: Circuit, part: Part, pin: Pin) -> bool:
    name, fact = c.pin_name(part, pin), c.pin_fact(part, pin)
    if not re.fullmatch(r"[AD]?V(?:DD|CC)[AD]?|VDDIO|VCCIO|IOVDD|VIN", name.upper().strip()):
        return False
    if not names.is_ground(c.net(part, pin)):
        return False
    if fact and re.search(r"gnd|ground|unused", fact.requirement, re.IGNORECASE):
        return False
    # A grounded supply pin is legitimate when a second supply input feeds the part.
    return not any(
        c.is_positive(c.net(part, p)) for p in part.pins if names.is_power_pin(c.pin_name(part, p))
    )


def _rail_fix(c: Circuit, part: Part, grounds: list[Pin], supplies: list[Pin]) -> Fix | None:
    """Swap the rails, or move stray ground pins to the only ground net."""
    ground_nets = {c.net(part, p) for p in supplies} or {c.only_ground()}
    rails = {c.net(part, p) for p in grounds}
    if len(ground_nets) != 1 or None in ground_nets or (supplies and len(rails) != 1):
        return None
    (ground,) = ground_nets
    edits = [EditOp(op="connect", ref=part.ref, pin=p.number, net=ground) for p in grounds]
    for pin in supplies:
        edits.append(EditOp(op="connect", ref=part.ref, pin=pin.number, net=min(rails)))
    return Fix(summary=f"Move {part.ref} supply and ground pins to the right rails", edits=edits)


def _unconditional(text: str) -> str:
    """Drops demands for a case this board may not be, but keeps those for an unused pin."""
    sentences = re.split(r"(?<=[.;])\s+", text)
    return " ".join(
        x
        for x in sentences
        if not re.match(r"(?:if|when|for)\b", x, re.IGNORECASE)
        or re.search(r"unused|not (?:used|needed|in use)", x, re.IGNORECASE)
    )


@rule("required-level-floating", "Pin that needs a defined level is floating", "error", ["facts"])
def required_level_floating(c: Circuit):
    for part in c.parts:
        facts = c.facts.get(part.ref)
        for pin in part.pins if facts else []:
            entries = [f for f in [*facts.pins, *facts.requirements] if f.number == pin.number]
            if hit := _open_supply(c, part, pin, entries):
                yield hit
                continue
            if c.direction(part, pin) == "output":
                continue
            text = " ".join(_unconditional(f"{f.function}. {f.requirement}") for f in entries)
            never = _NEVER_FLOAT.search(text)
            needed = never or _NEEDS_LEVEL.search(
                " ".join(_unconditional(f.requirement) for f in entries)
            )
            if not needed or (_CAPACITOR.search(text) and not never):
                continue
            if _FLOAT_OK.search(_NEVER_FLOAT.sub("", text)):
                continue
            net = c.net(part, pin)
            others = [(p, q) for p, q in c.on(net) if (p.ref, q.number) != (part.ref, pin.number)]
            if any(c.kind(p) != "C" for p, _ in others):
                continue
            absent = sorted({p.ref for p, _ in c.on_with_dnp(net) if p.dnp})
            note = f" {', '.join(absent)} on this net is marked DNP." if absent else ""
            note += c.mark_note((part, pin))
            name = c.pin_name(part, pin) or pin.name
            fact = next((f for f in entries if f.requirement), entries[0])
            yield Hit(
                title=f"{part.ref} pin {pin.number} ({name}) is floating",
                detail=(
                    f'The datasheet requires: "{(fact.requirement or fact.function)[:240]}". '
                    f"Nothing fitted sets its level, so its state is undefined.{note}"
                ),
                locations=[at(part, pin, net)],
                evidence=[
                    c.cite_net(net) if net else c.cite_part(part),
                    *[f.cite for f in entries if f.cite],
                ],
                confidence=0.7 if absent else 0.85,
                fix=None if absent else _level_fix(c, part, pin, text),
            )


def _open_supply(c: Circuit, part: Part, pin: Pin, entries: list[PinFact]) -> Hit | None:
    """A supply or ground pin the datasheet lists that is wired to nothing."""
    # Sheets often call a supply pin an input, or give a ground pin no direction.
    fact = next(
        (
            f
            for f in entries
            if f.cite
            and (
                f.direction == "power"
                or (f.direction != "output" and _SUPPLY_ROLE.search(f.function))
            )
        ),
        None,
    )
    if not fact or len(c.on_with_dnp(c.net(part, pin))) > 1:
        return None
    if not (names.is_power_pin(fact.name) or names.is_ground_pin(fact.name)):
        return None
    text = " ".join(f"{f.function}. {f.requirement}" for f in entries)
    if _FLOAT_OK.search(_NEVER_FLOAT.sub("", text)):
        return None
    # Pins of one name are usually joined inside the part, so it still works, but less well.
    twin = any(
        c.pin_name(part, p) == fact.name and len(c.on(c.net(part, p))) > 1
        for p in part.pins
        if p.number != pin.number
    )
    twin = twin and not _ALL_NEEDED.search(text)
    return Hit(
        title=f"{part.ref} pin {pin.number} ({fact.name}) is not connected",
        detail=(
            f"The datasheet lists pin {pin.number} as a supply or ground pin, and nothing "
            "connects to it. Every supply and ground pin must be wired unless the datasheet says "
            f"otherwise.{c.mark_note((part, pin))}"
        ),
        locations=[at(part, pin, c.net(part, pin))],
        evidence=[c.cite_part(part), fact.cite],
        confidence=0.7 if twin else 0.85,
        severity="warning" if twin else "error",
    )


def _level_fix(c: Circuit, part: Part, pin: Pin, text: str) -> Fix | None:
    """A pull resistor, when the datasheet names one direction and the part has one such rail."""
    up, down = _PULL_UP.search(text), _PULL_DOWN.search(text)
    if bool(up) == bool(down):
        return None
    rail = c.supply_net(part) if up else c.ground_net(part)
    if not rail:
        return None
    name = c.pin_name(part, pin)
    net = c.net(part, pin)
    edits = []
    if not net:
        net = c.new_net(
            f"{part.ref}_{re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_') or pin.number}"
        )
        edits.append(EditOp(op="connect", ref=part.ref, pin=pin.number, net=net))
    edits.append(c.new_part("R", "10k", rail, net))
    return Fix(summary=f"Pull {part.ref} {name} to {rail} with 10k", edits=edits)
