from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from ..checks.names import is_ground, supply
from ..models import Board, Design, Finding, Machine, Placement, Severity
from . import prompts
from .blocks import Blocks, inside, only_in_one, without
from .caller import Caller, Metered
from .copper import islands
from .currents import settle_currents, unplaced, unstated_drivers
from .errors import AuthorStop, finding
from .heat import heat, heat_findings, missing_loads
from .pinnames import listed
from .plan import (
    REF,
    Plan,
    PlanPart,
    apply_netlist,
    describe,
    netlist_design,
    resolve_pin,
)
from .schemas import (
    NetlistReply,
    NetlistWithBlocks,
    PartNeed,
    Pick,
    PickReply,
    RefuteReply,
    SpecReply,
    SpecWithBlocks,
    Supply,
)
from .sizes import forgotten, in_text, is_upper_limit, mismatch, pitch
from .symbols import SymbolHit
from .toolkit import Toolkit, place_pads

SYMBOLS, FOOTPRINTS = 6, 8
_SIZE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:x|×|\*|by)\s*(\d+(?:\.\d+)?)\s*(mm|cm|in(?:ch(?:es)?)?\b|\")",
    re.IGNORECASE,
)
_UNITS = {"mm": 1.0, "cm": 10.0}


def stated_sizes(text: str) -> list[tuple[float, float, bool]]:
    """Each width and height in the text, and whether it is worded as an upper limit."""
    found = []
    for match in _SIZE.finditer(text):
        a, b, unit = match.groups()
        scale = _UNITS.get(unit.lower(), 25.4)
        limit = is_upper_limit(text, match.start(), match.end())
        found.append((float(a) * scale, float(b) * scale, limit))
    return found


def _bad_refs(needs: list[PartNeed], taken: set[str]) -> list[str]:
    errors, seen = [], set(taken)
    for need in needs:
        if not REF.fullmatch(need.ref):
            errors.append(f"part ref {need.ref!r}: use capital letters and a number, such as U1")
        elif need.ref in seen:
            errors.append(f"part ref {need.ref!r} is used twice")
        seen.add(need.ref)
    return errors


async def read_spec(
    caller: Caller, text: str, machine: Machine, open_layers: bool = False,
    blocks: Blocks | None = None,
) -> SpecReply:  # fmt: skip
    sizes = stated_sizes(text)

    def check(reply: SpecReply) -> list[str]:
        if reply.impossible:
            return []
        uses = getattr(reply, "blocks", [])
        errors = _bad_refs(reply.parts, {u.ref for u in uses})
        errors += blocks.check(uses) if blocks else []
        if not reply.parts and not uses:
            errors.append("parts is empty: list every component")
        said = [text, *reply.assumptions, *(f"{p.value}. {p.role}" for p in reply.parts)]
        errors += forgotten("\n".join(said), reply.parts)
        given = (reply.width, reply.height)
        same = [
            limit for a, b, limit in sizes for c, d in (given, given[::-1])
            if abs(a - c) < 0.05 and abs(b - d) < 0.05
        ]  # fmt: skip
        if bool(reply.width) != bool(reply.height):
            errors.append("width and height: give both, or 0 for both")
        elif reply.width and not same and not _mentions(text, given):
            errors.append(
                f"width {reply.width:g} and height {reply.height:g} are not in the description; "
                "use 0 when it gives no board size"
            )
        elif same and all(same) and reply.size_is == "exact":
            errors.append('size_is: the description gives this size as a limit, so use "at most"')
        return errors

    if blocks is None:
        return await caller.ask("spec", prompts.spec(text, machine, open_layers), SpecReply, check)
    prompt = prompts.spec(text, machine, open_layers, blocks.prompt(machine))
    return await caller.ask("spec", prompt, SpecWithBlocks, check)


def check_refs(spec: SpecReply, blocks: Blocks | None = None) -> None:
    """Stop if an approved first step names parts twice or in a form that cannot be used."""
    uses = getattr(spec, "blocks", [])
    errors = _bad_refs(spec.parts, {u.ref for u in uses})
    errors += blocks.check(uses) if blocks else []
    if not spec.parts and not uses and not spec.impossible:
        errors.append("it lists no parts")
    if errors:
        raise AuthorStop("author.spec", "The approved plan cannot be used", "; ".join(errors))


def _mentions(text: str, size: tuple[float, float]) -> bool:
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
    return all(
        any(abs(n * unit - side) < 0.05 for n in numbers for unit in (1, 10, 25.4))
        for side in size
    )


def _search(toolkit: Toolkit, need: PartNeed) -> tuple[list, list]:
    symbols: dict[str, object] = {}
    footprints: dict[str, dict] = {}
    for query in need.symbol_queries:
        for hit in toolkit.search_symbols(query, SYMBOLS):
            symbols.setdefault(hit.source, hit)
    symbols = dict(list(symbols.items())[: 2 * SYMBOLS])
    for query in need.footprint_queries:
        for hit in toolkit.search_parts(query, FOOTPRINTS):
            footprints.setdefault(
                hit.source, {"name": hit.source, "about": hit.description[:80]}
            )
    for hit in symbols.values():
        if hit.footprint:
            footprints.setdefault(
                hit.footprint, {"name": hit.footprint, "about": f"set by symbol {hit.name}"}
            )
    if any(d.kind == "pitch" for d in need.dimensions):
        for source, entry in footprints.items():
            with contextlib.suppress(ValueError):
                if gap := pitch(toolkit.load_part(source)):
                    entry["about"] = f"pads {gap:g} mm apart. {entry['about']}"
    return list(symbols.values()), list(footprints.items())[: 2 * FOOTPRINTS]


# Library words for a kind of part, for when the words of the model found nothing that fits.
COMMON = {
    "SW": (["SW_SPDT", "SW_SPST"], ["SW_SPDT", "slide switch"]),
    "J": (["Conn_01x02", "Conn_01x04"], ["PinHeader_2.54mm Vertical", "TerminalBlock"]),
    "K": (["Relay_SPDT", "Relay_SPST-NO"], ["Relay_SPDT"]),
    "Q": (["Q_NMOS", "Q_NPN"], ["SOT-23"]),
    "D": (["D_Schottky", "LED"], ["D_SOD-123", "LED_0805"]),
}
STAND_IN = {
    n: (f"Connector_Generic:Conn_01x0{n}", f"Connector_PinHeader_2.54mm:PinHeader_1x0{n}_P2.54mm_Vertical")
    for n in (2, 3)
}  # fmt: skip
_TWO_PINS = re.compile(r"push|button|tactile|momentary|spst|reset", re.IGNORECASE)


def _wider(toolkit: Toolkit, need: PartNeed) -> tuple[list, list]:
    """The search of `need` and then one by its role and the usual parts of its kind."""
    symbols, footprints = _search(toolkit, need)
    kind = need.ref.rstrip("0123456789")
    names, shapes = COMMON.get(kind, ([], []))
    more = need.model_copy(
        update={"symbol_queries": [need.role, *names], "footprint_queries": [need.role, *shapes]}
    )
    extra, others = _search(toolkit, more)
    seen, shown = {s.source for s in symbols}, {source for source, _ in footprints}
    return (
        symbols + [s for s in extra if s.source not in seen],
        footprints + [f for f in others if f[0] not in shown],
    )


def _stand_in(toolkit: Toolkit, machine: Machine, need: PartNeed) -> PlanPart | None:
    """A pin header in the place of a switch that the library does not have."""
    if need.ref.rstrip("0123456789") not in ("SW", "S"):
        return None
    symbol, footprint = STAND_IN[2 if _TWO_PINS.search(f"{need.role} {need.value}") else 3]
    pick = Pick(ref=need.ref, symbol=0, footprint=0, reason="", symbol_queries=[], footprint_queries=[],
                value="Pin header for a switch")  # fmt: skip
    hit = SymbolHit(source=symbol, name=symbol, description="")
    part, _, _ = _take(toolkit, machine, need, pick, [hit], [(footprint, {})])
    if part:
        part.stand_in = True
        part.role = f"{need.role}: pin header for a switch on wires, the library has no such switch"
    return part


_LEFT_OPEN = re.compile(
    r"\b(?:similar|equivalent|compatible|such as|e\.g|for example|something like|alternative|or another)\b",
    re.IGNORECASE,
)


def missing_named(toolkit: Toolkit, needs: list[PartNeed], text: str) -> AuthorStop | None:
    """Why to stop now: a chip that the description names and the library does not have."""
    plain, open_choice = _key(text), bool(_LEFT_OPEN.search(text))
    for need in needs:
        module = any(q.startswith("Conn_") for q in need.symbol_queries)
        if need.ref.rstrip("0123456789") != "U" or module or open_choice:
            continue
        words = re.findall(r"[A-Za-z0-9-]{5,}", need.value)
        numbers = [w for w in words if re.search(r"[A-Za-z]", w) and re.search(r"\d", w)]
        named = [w for w in numbers if _key(w)[:6] in plain]
        if not named:
            continue
        # The library names some chips without their maker or package letters, such as 4017 or LM35.
        cores = [re.sub(r"^sn(?=\d)|[a-z]+$", "", _key(w)) for w in named]
        digits = [d for w in named for d in re.findall(r"\d{4,}", w)]
        queries = {*named, *need.symbol_queries, *cores, *digits}
        hits = [h for q in sorted(queries) for h in toolkit.search_symbols(q, SYMBOLS)]
        names = {_key(h.name) for h in hits}
        if any(
            _key(w)[:6] in name or (len(name) > 3 and re.search(r"\d", name) and name in _key(w))
            for w in named for name in names
        ) or any(name.startswith(core) for core in cores for name in names if len(core) > 3):
            continue
        near = list(dict.fromkeys(h.name for h in toolkit.search_symbols(need.role, 4)))
        found = f" It has, for example, {', '.join(near)}, not checked for this board." if near else ""
        return AuthorStop(
            "author.parts", f"The part library has no {named[0]}",
            f"{need.ref} ({need.role}): the description names it, so nothing else was put in its place."
            f'{found} Name another part, write "or similar", or ask for a pin header for a ready module.',
        )  # fmt: skip
    return None


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _pins_are(numbers: list[str]) -> str:
    return f"pins {listed(numbers)} are" if len(numbers) > 1 else f"pin {numbers[0]} is"


def _nameless(toolkit: Toolkit, source: str) -> str:
    unknown = toolkit.pin_names(source)[1]
    if not unknown:
        return ""
    return f" (pin{'s' * (len(unknown) > 1)} {listed(unknown)} have no known function)"


_CONTACTS = re.compile(r"(NO|NC|COM)\d?")


def swapped_contacts(plan: Plan) -> list[Finding]:
    """Nets named after one contact of a relay or switch that sit on another one."""
    found = []
    for net, pins in plan.nets.items():
        said = {m[1] for t in re.split(r"[^A-Z0-9]+", net.upper()) if (m := _CONTACTS.fullmatch(t))}
        held = [
            (r, n, m[1]) for r, n in pins
            if (part := plan.part(r)) and (m := _CONTACTS.fullmatch(part.pin_name(n)))
        ]  # fmt: skip
        # Contacts of two parts on one net are a chain, where the name can mean either.
        if len(said) == 1 and len(held) == 1 and held[0][2] not in said:
            ref, number, name = held[0]
            found.append(
                finding(
                    "author.contact-swapped", f"{ref}.{number} is {name}, but it is on net {net}",
                    "The name of the pin comes from the library. Put the net on the contact it is named "
                    "after.", key=f"{ref}.{number}", locations=[{"ref": ref, "pin": number, "net": net}],
                )
            )  # fmt: skip
    return found


async def choose_parts(
    caller: Caller, toolkit: Toolkit, machine: Machine, needs: list[PartNeed], text: str = ""
) -> list[PlanPart]:
    """Real library parts for each need, with pins and pads that agree."""
    if not needs:
        return []
    if gone := await asyncio.to_thread(missing_named, toolkit, needs, text):
        raise gone
    wanted = {n.ref: n for n in needs}
    found: dict[str, tuple[list, list]] = {}
    chosen: dict[str, PlanPart] = {}
    refused: set[tuple[str, str]] = set()
    why: dict[str, str] = {}
    worn_out = False

    async def search() -> list[dict]:
        for ref, need in wanted.items():
            if ref not in found:
                look = _wider if ref in why else _search
                found[ref] = await asyncio.to_thread(look, toolkit, need)
        return [
            {
                "ref": ref,
                "role": need.role,
                **({"refused_before": why[ref]} if ref in why else {}),
                "value": need.value + ("" if _named(text, need) else " (assumed)"),
                "stated_sizes": [
                    f"{d.kind} {d.mm:g} mm{'' if in_text(text, d.mm) else ' (assumed)'}"
                    for d in need.dimensions
                ],
                "symbols": [
                    f"{n}: {h.name[:60]} - {h.description[:120]}{_nameless(toolkit, h.source)}"
                    for n, h in enumerate(found[ref][0])
                ],
                "footprints": [
                    f"{n}: {f['name'][:90]} - {f['about']}" for n, (_, f) in enumerate(found[ref][1])
                ],
            }
            for ref, need in wanted.items()
        ]

    for _ in range(3):
        listing = await search()
        again: dict[str, list[str]] = {}
        failed: dict[str, str] = {}

        def check(reply: PickReply, again=again, failed=failed) -> list[str]:
            again.clear()
            failed.clear()
            errors = []
            picks = {p.ref: p for p in reply.picks}
            for ref in picks.keys() - wanted.keys():
                errors.append(f"{ref!r} is not one of the parts asked for")
            for ref, need in wanted.items():
                chosen.pop(ref, None)
                if ref not in picks:
                    failed[ref] = "no choice given"
                    errors.append(f"{ref}: no choice given")
                    continue
                part, problem, retry = _take(toolkit, machine, need, picks[ref], *found[ref])
                if part and (wrong := mismatch(part, need.dimensions)):
                    sure = [d for d in need.dimensions if in_text(text, d.mm)]
                    # An assumed size may itself be wrong, so a second equal choice stands.
                    if mismatch(part, sure) or (ref, part.source) not in refused:
                        refused.add((ref, part.source))
                        failed[ref] = f"footprint {part.shape.name} does not fit: {wrong}"
                        errors.append(
                            f"{ref}: footprint {part.shape.name} does not fit: {wrong}. Choose "
                            "another, or answer -1 with new search words. If only the assumed "
                            "size is wrong, choose it again"
                        )
                        continue
                    part.doubt = wrong
                if part and part.unnamed and (ref, part.symbol) not in refused:
                    refused.add((ref, part.symbol))
                    failed[ref] = (
                        f"symbol {part.symbol.partition(':')[2]} does not say what its "
                        f"{_pins_are(part.unnamed)}"
                    )
                    errors.append(
                        f"{ref}: {failed[ref]}. Choose a part with named pins, or answer -1 with new "
                        "search words. If no other part does the job, choose it again"
                    )
                    continue
                if part:
                    chosen[ref] = part
                elif retry:
                    again[ref] = retry
                    failed[ref] = picks[ref].reason
                else:
                    failed[ref] = problem
                    errors.append(problem)
            return errors

        try:
            reply = await caller.ask("parts", prompts.pick(listing), PickReply, check)
        except AuthorStop as e:
            if e.rule != "author.parts" or not failed:
                raise
            why |= failed
            if worn_out:
                break
            worn_out, reply = True, PickReply(picks=[])
        why |= failed
        if not failed:
            return [chosen[n.ref] for n in needs]
        for pick in reply.picks:
            if pick.ref in again:
                need = wanted[pick.ref]
                wanted[pick.ref] = need.model_copy(
                    update={
                        "symbol_queries": pick.symbol_queries or need.symbol_queries,
                        "footprint_queries": pick.footprint_queries or need.footprint_queries,
                    }
                )
        for ref in list(wanted):
            found.pop(ref, None)
            if ref not in failed:
                del wanted[ref]
    for ref, need in wanted.items():
        if ref not in chosen and (part := _stand_in(toolkit, machine, need)):
            chosen[ref] = part
    if all(n.ref in chosen for n in needs):
        return [chosen[n.ref] for n in needs]
    names = ", ".join(
        f"{n.ref} ({n.value}: {n.role}): {why[n.ref]}" for n in wanted.values() if n.ref not in chosen
    )
    raise AuthorStop("author.parts", "No library part fits", names)


def _take(
    toolkit: Toolkit, machine: Machine, need: PartNeed, pick: Pick, symbols: list, footprints: list
) -> tuple[PlanPart | None, str, list[str]]:
    """The chosen part, or an error to send back, or new queries to try."""
    ref = need.ref
    if pick.symbol == -1 or pick.footprint == -1:
        queries = [*pick.symbol_queries, *pick.footprint_queries]
        return None, "", queries or [need.role]
    for kind, n, options in (
        ("symbol", pick.symbol, symbols),
        ("footprint", pick.footprint, footprints),
    ):
        if not 0 <= n < len(options):
            return None, f"{ref}: {kind} {n} is not in the list of {len(options)}", []
    try:
        symbol = toolkit.load_symbol(symbols[pick.symbol].source)
        source = footprints[pick.footprint][0]
        shape = toolkit.load_part(source)
    except ValueError as e:
        return None, f"{ref}: {e}", []
    pins = {p.number: p for p in symbol.pins}
    proven, unnamed = toolkit.pin_names(symbols[pick.symbol].source)
    shape.pin_names = {n: p.name for n, p in pins.items() if p.name} | proven
    part = PlanPart(
        ref=ref, value=pick.value.strip() or need.value, role=need.role, source=source, shape=shape,
        symbol=symbols[pick.symbol].source,
        pin_types={n: p.etype for n, p in pins.items()},
        datasheet="" if symbol.datasheet == "~" else symbol.datasheet,
        mouth=toolkit.find_mouth(source) if ref[0] in "JP" else None,
        unnamed=unnamed,
    )  # fmt: skip
    if not pins:
        return None, f"{ref}: symbol {symbol.name} has no pins", []
    if missing := sorted(set(pins) - set(part.numbers)):
        listed = ", ".join(f"{n} ({pins[n].name})" if pins[n].name else n for n in missing[:8])
        return None, (
            f"{ref}: symbol {symbol.name} has pins {listed}, but footprint {shape.name} only has "
            f"pads {', '.join(part.numbers[:20])}. Choose a matching pair"
        ), []  # fmt: skip
    part.joined = touching_pads(toolkit, part)
    if problem := unmakeable(toolkit, machine, part):
        return None, f"{ref}: {machine.name} cannot make footprint {shape.name}: {problem}", []
    return part, "", []


def _named(text: str, need: PartNeed) -> bool:
    """Whether the part number in this value, if there is one, comes from the description."""
    if need.ref.rstrip("0123456789") in ("R", "C", "L", "FB", "H") or need.value.startswith("Conn"):
        return True
    words = re.findall(r"[A-Za-z0-9-]{5,}", need.value)
    numbers = [w for w in words if re.search(r"[A-Za-z]", w) and re.search(r"\d", w)]
    plain = re.sub(r"[^a-z0-9]", "", text.lower())
    return not numbers or any(re.sub(r"[^a-z0-9]", "", n.lower())[:6] in plain for n in numbers)


def _alone(part: PlanPart, owner: dict[tuple[str, str], str]) -> Design:
    design = netlist_design(Plan(title="part", parts=[part]))
    pads = place_pads(part, Placement(x=0, y=0), owner)
    design.board = Board(layers=["F.Cu", "B.Cu"], pads=pads)
    return design


def touching_pads(toolkit: Toolkit, part: PlanPart) -> list[list[str]]:
    """Pins whose pads overlap by design, such as A1 and B12 of a USB-C receptacle."""
    groups = []
    for island in islands(_alone(part, {}), toolkit.pairs):
        numbers = {s.pin for s in island if s.pin}
        if len(numbers) > 1:
            groups.append(sorted(numbers))
    return sorted(groups)


def unmakeable(toolkit: Toolkit, machine: Machine, part: PlanPart) -> str:
    """Why this footprint alone breaks the machine's limits, or an empty string."""
    first = {n: group[0] for group in part.joined for n in group}
    owner = {(part.ref, n): f"{part.ref}-{first.get(n, n)}" for n in part.numbers}
    design = _alone(part, owner)
    faults = [f for f in toolkit.machine_check(design, machine) if f.severity == Severity.error]
    return faults[0].detail if faults else ""


def _objections(plan: Plan, reply: RefuteReply) -> tuple[list[Finding], int]:
    """Objections that point at something real, and how many did not."""
    index = {p.ref: p for p in plan.parts}
    kept, dropped = [], 0
    for item in reply.objections:
        places = [
            {"ref": r, "pin": n}
            for text in item.pins
            for r, n in resolve_pin(index, re.sub(r"\s*\(.*\)$", "", text))[0]
        ]
        places += [{"net": n} for n in item.nets if n in plan.nets]
        if not places:
            dropped += 1
            continue
        severity = Severity(item.severity)
        if only_in_one(
            plan.blocks, [(p.get("ref"), p.get("pin"), p.get("net")) for p in places]
        ):
            severity = Severity.warning
        kept.append(
            finding(
                "author.refuted",
                item.claim[:160],
                f"{item.claim} Requirement: {item.requirement}",
                severity,
                key=str(len(kept)),
                locations=places,
                origin="review",
                confidence=0.7,
            )
        )
    return kept, dropped


def _outside(plan: Plan, reply: RefuteReply) -> list[Finding]:
    """Pins that the circuit can drive beyond what their datasheet allows."""
    index = {p.ref: p for p in plan.parts}
    found = {}
    for item in reply.ranges:
        pins = resolve_pin(index, re.sub(r"\s*\(.*\)$", "", item.pin))[0]
        # Without datasheet facts for the chip the range would come from memory.
        if not pins or pins[0][0] not in plan.facts:
            continue
        ref, number = pins[0]
        low, high = item.allowed_low, item.allowed_high
        room = 0.01 * max(1.0, abs(item.low), abs(item.high))
        if (low is None or item.low >= low - room) and (high is None or item.high <= high + room):
            continue
        shown = f"{'' if low is None else f'{low:g}'} to {'' if high is None else f'{high:g}'} V"
        name = f"{ref}.{index[ref].label(number)}"
        found[ref, number, item.kind] = finding(
            "author.pin-range",
            f"{name} can leave its {item.kind} range",
            f"The circuit can put {item.low:g} to {item.high:g} V on it; allowed is {shown}. "
            f"{item.when} Datasheet: {item.fact}",
            Severity.error if item.kind == "absolute" else Severity.warning,
            key=f"{ref}.{number}-{item.kind}",
            locations=[{"ref": ref, "pin": number}],
            evidence=[{"source": plan.facts[ref].source, "quote": item.fact[:300]}],
            origin="review",
            confidence=0.7,
        )
    return list(found.values())


async def write_circuit(
    caller: Caller,
    toolkit: Toolkit,
    machine: Machine,
    text: str,
    spec: SpecReply,
    plan: Plan,
    emit: Callable[..., None],
    *,
    cache: Path,
    rounds: int = 3,
    blocks: Blocks | None = None,
    supplies: Sequence[Supply] = (),
) -> tuple[Plan, list[Finding]]:
    """A netlist that passes the pin rules, the circuit checks and a fresh reviewer.

    Returns the plan and what still stands against it. Errors in that list mean it is not proven.
    """
    asked = {"requirements": spec.requirements, "assumptions": spec.assumptions}
    notes: list[str] = []
    facts = _Facts(caller, toolkit, cache, emit)
    previous: NetlistReply | None = None
    standing: list[Finding] = []
    for attempt in range(1, rounds + 1):
        plan, previous = await _netlist(
            caller, toolkit, machine, text, asked, plan, notes, previous, facts, blocks,
            supplies,
        )  # fmt: skip
        emit("netlist", attempt=attempt, **describe(plan))
        checks = [
            *toolkit.circuit_check(netlist_design(plan), plan.facts), *heat_findings(plan),
            *swapped_contacts(plan),
        ]
        if forgot := unplaced(plan, text):
            checks.append(
                finding(
                    FORGOTTEN, f"The description names a current, but no current is given for "
                    f"{', '.join(forgot)}"[:200],
                    "Give it in currents if the description ties it to that load; else leave it out.",
                    Severity.warning, locations=[{"net": n} for n in forgot],
                )
            )  # fmt: skip
        circuit = describe(plan)
        reply = await caller.ask(
            "refute",
            prompts.refute(text, circuit, facts_data(plan), [h.model_dump() for h in heat(plan)]),
            RefuteReply,
            system=prompts.REFUTE_SYSTEM,
        )
        objections, dropped = _objections(plan, reply)
        standing = [*checks, *objections, *_outside(plan, reply)]
        emit(
            "review",
            attempt=attempt,
            findings=[f.model_dump(mode="json") for f in standing],
            dropped=dropped,
        )
        # Warnings are worth one more try, but only errors keep the circuit from going on.
        serious = [f for f in standing if f.severity == Severity.error]
        # A gap is a figure nobody has, so another round cannot fill it.
        useful = [f for f in standing if f.severity == Severity.warning and not f.is_gap]
        useful = [f for f in useful if not only_in_one(plan.blocks, _places(f))]
        if not serious and (attempt > 1 or not useful):
            break
        notes = [f"{f.severity}: {f.title}. {f.detail}"[:700] for f in [*serious, *useful]]
        notes.append(
            "Fix each point that is right. If a point is wrong, keep the circuit and say why in "
            "notes."
        )
    said = [
        finding("author.note", f"Designer's note: {n}"[:160], n, Severity.info, key=str(k))
        for k, n in enumerate(previous.notes)
    ]
    standing = [f for f in standing if f.rule != FORGOTTEN]
    sheets = {
        ref: await toolkit.read_sheet(plan.facts[ref].source, cache)
        for ref in unstated_drivers(plan, text) if ref in plan.facts
    }  # fmt: skip
    plan, lost = with_supplies(settle_currents(plan, text, sheets), supplies)
    return plan, [*standing, *facts.gaps, *said, *lost]


def _places(found: Finding) -> list[tuple[str | None, str | None, str | None]]:
    return [(p.ref, p.pin, p.net) for p in found.locations if p.ref or p.net]


class _Facts:
    """Datasheet facts for the chosen chips, read again only when the parts change."""

    def __init__(self, caller: Caller, toolkit: Toolkit, cache: Path, emit) -> None:
        self._caller, self._toolkit, self._cache, self._emit = caller, toolkit, cache, emit
        self._known: list | None = None
        self.gaps: list[Finding] = []

    async def add(self, plan: Plan) -> Plan:
        chips = [(p.ref, p.value, p.source, p.datasheet) for p in plan.parts]
        ready = {ref: f for b in plan.blocks for ref, f in b.facts.items()}
        plain = plan.model_copy(update={"parts": without(plan.parts, plan.blocks)})
        if chips == self._known:
            return plan
        self._emit("step_started", step="facts")
        # Datasheets the user adds are looked for beside this path.
        design = netlist_design(plain).model_copy(update={"source": str(self._cache / "author")})
        self._cache.mkdir(parents=True, exist_ok=True)
        found = await self._toolkit.gather_facts(
            design, Metered(self._caller, "facts"), self._cache
        )
        notes = self._toolkit.facts_notes(design, found, self._cache)
        self.gaps = [
            finding(
                "author.no-facts", "Not checked against a datasheet", note, Severity.info,
                key=str(n), is_gap=True,
            )
            for n, note in enumerate(notes)
        ]  # fmt: skip
        self._emit(
            "facts",
            parts=[
                {"ref": ref, "mpn": f.mpn, "source": f.source, "pins": len(f.pins),
                 "limits": len(f.limits), "requirements": len(f.requirements)}
                for ref, f in found.items()
            ],
            missing=notes,
        )  # fmt: skip
        self._known = chips
        return plan.model_copy(update={"facts": {**found, **ready}})


MAX_FACTS = 45
FORGOTTEN = "author.forgotten-current"


def facts_data(plan: Plan, skip: Iterable[str] = ()) -> dict:
    """Cited limits and needs of each chip, as plain data for a prompt."""
    out = {}
    for ref, facts in plan.facts.items():
        part = plan.part(ref)
        if part is None or ref in skip:
            continue

        def at(number: str | None, part=part) -> str:
            return f"{part.ref}.{part.label(number)}: " if number in part.numbers else ""

        limits = []
        for x in facts.limits[:MAX_FACTS]:
            ends = {"min": x.min, "typ": x.typ, "max": x.max}
            shown = ", ".join(f"{k} {v:g}" for k, v in ends.items() if v is not None)
            quote = f" [{x.cite.quote[:160]}]" if x.cite else ""
            limits.append(f"{at(x.pin)}{x.parameter[:80]}: {shown} {x.unit} ({x.kind}){quote}")
        needs = [f"{at(p.number)}{p.requirement[:300]}" for p in facts.requirements[:MAX_FACTS]]
        out[ref] = {"limits": limits, "requirements": needs}
    return out


def with_supplies(plan: Plan, supplies: Sequence[Supply]) -> tuple[Plan, list[Finding]]:
    """The plan with each approved current as the least its net carries, and those without a net."""
    amps, volts, lost = dict(plan.currents), dict(plan.volts), []
    for s in supplies:
        near = {n for n, pins in plan.nets.items() if any(r in s.refs for r, _ in pins)}
        ground = {n for n in near if is_ground(n)}
        near = {n for n in near if not is_ground(n)}
        known = {n: volts.get(n) or supply(n)[1] for n in near}
        same = [n for n, v in known.items() if v and s.volts and abs(v - s.volts) <= 0.1 * abs(v)]
        # Without a voltage only a part with a single live net leaves no doubt.
        found = same or (near if len(near) == 1 else [])
        for net in found:
            amps[net] = max(amps.get(net, 0), s.amps)
            if s.volts:
                volts.setdefault(net, s.volts)
        # What goes in comes back through the ground of the same part.
        if found and len(ground) == 1:
            net = ground.pop()
            amps[net] = max(amps.get(net, 0), s.amps)
        if s.amps and not found:
            name = s.name or ", ".join(s.refs)
            lost.append(
                finding(
                    "author.supply-not-found", f"No net was found for the approved supply {name}"[:160],
                    f"Its {s.amps:g} A were not checked against any track.", Severity.warning,
                    key=name, is_gap=True,
                )
            )  # fmt: skip
    return plan.model_copy(update={"currents": amps, "volts": volts}), lost


async def _netlist(
    caller: Caller,
    toolkit: Toolkit,
    machine: Machine,
    text: str,
    asked: dict,
    plan: Plan,
    notes: list[str],
    previous: NetlistReply | None,
    facts: _Facts,
    blocks: Blocks | None = None,
    supplies: Sequence[Supply] = (),
) -> tuple[Plan, NetlistReply]:
    points = list(notes)
    if previous:
        points.insert(0, "Your last netlist: " + json.dumps(previous.model_dump()["nets"]))
    for _ in range(3):
        plan = await facts.add(plan)
        current = plan

        def check(reply: NetlistReply, current=current) -> list[str]:
            uses, held = getattr(reply, "blocks", []), inside(current.blocks)
            taken = {p.ref for p in current.parts} | {b.ref for b in current.blocks}
            errors = _bad_refs(reply.add_parts, taken | {u.ref for u in uses})
            errors += [f"remove_parts: no part {r!r}" for r in reply.remove_parts if r not in taken]
            errors += [
                f"remove_parts: {r} is inside {held[r]}; only the whole of {held[r]} can go"
                for r in reply.remove_parts if r in held
            ]  # fmt: skip
            errors += blocks.check(uses) if blocks else []
            if errors or reply.add_parts or reply.remove_parts or uses:
                return errors
            planned, errors = apply_netlist(current, reply)
            if blocks and not errors:
                planned, errors = blocks.settle(planned)
            return errors or missing_loads(with_supplies(planned, supplies)[0])

        reply = await caller.ask(
            "netlist",
            prompts.netlist(
                text, asked, describe(plan, nets=False), points,
                facts_data(plan, inside(plan.blocks)),
            ),
            NetlistWithBlocks if blocks else NetlistReply,
            check,
        )  # fmt: skip
        uses = getattr(reply, "blocks", [])
        if not reply.add_parts and not reply.remove_parts and not uses:
            done = apply_netlist(plan, reply)[0]
            done = blocks.settle(done)[0] if blocks else done
            return with_supplies(done, supplies)[0], reply
        added = (
            await choose_parts(caller, toolkit, machine, reply.add_parts, text)
            if reply.add_parts
            else []
        )
        values = {v.ref: v.value for v in reply.values}
        gone = {*reply.remove_parts, *(u.ref for u in uses)}
        stay = [b for b in plan.blocks if b.ref not in gone]
        gone |= {ref for ref, b in inside(plan.blocks).items() if b in gone}
        kept = [
            p.model_copy(update={"value": values.get(p.ref, p.value)})
            for p in plan.parts
            if p.ref not in gone
        ]
        if not kept + added and not uses:
            raise AuthorStop("author.netlist", "The netlist step removed every part")
        plan = plan.model_copy(update={"parts": kept + added, "blocks": stay})
        if uses:
            plan = blocks.insert(plan, uses, toolkit, machine)
        points.append(
            f"The parts list now has your changes (added: {[p.ref for p in added]}, removed: "
            f"{reply.remove_parts}). Your last netlist: {json.dumps(reply.model_dump()['nets'])}. "
            "Send the complete netlist with add_parts and remove_parts empty."
        )
    raise AuthorStop("author.netlist", "The netlist step kept changing the parts list")
