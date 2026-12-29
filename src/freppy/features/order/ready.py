from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from ...author.copper import WIRE_LINK
from ...engine.findings import faults
from ...ingest import IngestError
from ...machine import check_machine
from ...models import Design, Finding, Machine, Model, Severity
from .board import Origin
from .files import Files
from .makers import Maker, Row
from .proof import LayerProof, Proof

UNCONNECTED = "drc_unconnected_items"
_POLAR = re.compile(r"(^|[_:-])(CP|C_Pol|D|LED)[_-]|polar|tantal|elec", re.IGNORECASE)


class Entry(Model):
    """One line of the list. `stop`: do not order yet. `look`: look at it first."""

    id: str
    state: Literal["stop", "look", "fine"]
    title: str
    detail: str = ""
    refs: list[str] = Field([])
    nets: list[str] = Field([])
    points: list[tuple[float, float]] = Field([])


class Turn(Model):
    """`known`: a half turn changes nothing, or the user compared it with the maker's preview."""

    ref: str
    package: str
    number: str
    side: str
    rotation: float
    added: float = 0
    known: Literal["same", "checked", ""] = ""


def many(count: int, what: str) -> str:
    return f"{count} {what}" + ("" if count == 1 else "s")


def _a(name: str) -> str:
    return f"an {name}" if name.startswith("L") else f"a {name}"


def _named(items: list[str], most: int = 6) -> str:
    more = f" and {len(items) - most} more" if len(items) > most else ""
    return ", ".join(items[:most]) + more


def _entry(id: str, state: str, title: str, detail: str = "", found: list[Finding] = ()) -> Entry:
    places = [loc for f in found for loc in f.locations]
    return Entry(
        id=id, state=state, title=title, detail=detail,
        refs=sorted({p.ref for p in places if p.ref})[:200],
        nets=sorted({p.net for p in places if p.net})[:200],
        points=[(p.x, p.y) for p in places if p.x is not None and p.y is not None][:200],
    )  # fmt: skip


def wire_links(design: Design) -> list[str]:
    return [p.ref for p in design.parts if p.value == WIRE_LINK]


def symmetric(design: Design, row: Row) -> bool:
    """Two equal pads and no polarity, so a half turn changes nothing."""
    pads = [p for p in design.board.pads if p.ref == row.ref]
    if len(pads) != 2 or not re.match(r"(R|C|L|FB)\d", row.ref):
        return False
    part = design.part(row.ref)
    words = f"{row.package} {row.value} {part.lib_id or '' if part else ''}"
    same = abs(pads[0].width - pads[1].width) + abs(pads[0].height - pads[1].height) < 1e-3
    # Tools disagree on the sign of the angle on the bottom, which only right angles survive.
    safe = row.side == "top" or row.rotation % 90 < 1e-6
    return same and safe and not _POLAR.search(words)


def turn_key(maker: str, row: Row) -> str:
    angle = [f"{row.rotation % 360:g}"] if row.side == "bottom" else []
    return "|".join((maker, row.package, row.number or row.value, row.side, *angle))


def turns(design: Design, rows: list[Row], maker: Maker, known: dict[str, float]) -> list[Turn]:
    """`rows` as KiCad gives them, before a turn by the user."""
    found = []
    for row in rows:
        key = turn_key(maker.name, row)
        state = "checked" if key in known else "same" if symmetric(design, row) else ""
        found.append(
            Turn(ref=row.ref, package=row.package, number=row.number, side=row.side,
                 rotation=round((row.rotation + known.get(key, 0)) % 360, 4), added=known.get(key, 0), known=state)
        )  # fmt: skip
    return found


def _drc(findings: list[Finding] | None, why: str, design: Design) -> list[Entry]:
    if findings is None:
        return [Entry(id="drc", state="stop", title="KiCad's rule check did not run", detail=why)]
    gaps = [f for f in findings if f.is_gap]
    if gaps:
        return [_entry("drc", "stop", "KiCad's rule check did not finish", gaps[0].title, gaps)]
    links = Counter(
        p.pins[0].net for p in design.parts if p.value == WIRE_LINK and p.pins and p.pins[0].net
    )
    open_, wired = [], 0
    for f in findings:
        if f.rule != UNCONNECTED:
            continue
        net = next((loc.net for loc in f.locations if loc.net), None)
        if links[net] > 0:
            links[net] -= 1
            wired += 1
        else:
            open_.append(f)
    rest = [f for f in findings if f.rule != UNCONNECTED]
    errors = [f for f in rest if f.severity == Severity.error]
    warnings = [f for f in rest if f.severity == Severity.warning]
    out = []
    if open_:
        nets = sorted({loc.net for f in open_ for loc in f.locations if loc.net})
        out.append(_entry("unrouted", "stop", f"{many(len(open_), 'connection')} not routed",
                          f"On {_named(nets)}." if nets else "", open_))  # fmt: skip
    else:
        note = f"KiCad does not know the {many(wired, 'wire link')}." if wired else ""
        out.append(Entry(id="unrouted", state="fine", title="Every net is routed", detail=note))
    if errors:
        kinds = Counter(f.title for f in errors)
        text = "; ".join(f"{t} ({n})" for t, n in kinds.most_common(4))
        out.append(_entry("drc", "stop", f"KiCad's rule check finds {many(len(errors), 'error')}",
                          text, errors))  # fmt: skip
    elif warnings:
        kinds = Counter(f.title for f in warnings)
        text = "; ".join(f"{t} ({n})" for t, n in kinds.most_common(4))
        out.append(_entry("drc", "look",
                          f"KiCad's rule check: no errors, {many(len(warnings), 'warning')}",
                          text, warnings))  # fmt: skip
    else:
        out.append(Entry(id="drc", state="fine",
                         title="KiCad finds no other broken rule" if open_
                         else "KiCad's rule check finds nothing"))  # fmt: skip
    return out


def _currents(origin: Origin, filled: Design) -> Entry:
    unknown = Entry(
        id="current", state="look", title="Not checked: copper width against current",
        detail="No current is recorded for this board. Look at the supply tracks yourself.",
    )  # fmt: skip
    if not origin.plan or not origin.machine:
        return unknown
    from ...author.ampacity import net_amps, thin_copper
    from ...author.saved import read_plan
    from ...author.toolkit import Toolkit

    try:
        plan = read_plan(origin.plan, origin.machine).plan
        amps = net_amps(plan)
        if not amps:
            return unknown
        thin = thin_copper(plan, filled, origin.machine, Toolkit())
    except (ValueError, KeyError) as exc:
        return unknown.model_copy(update={"detail": f"The saved circuit could not be used: {exc}"})
    if thin:
        return _entry("current", "stop", f"Copper too thin for its current on {many(len(thin), 'net')}",
                      " ".join(f"{f.title}. {f.detail}" for f in thin[:3]), thin)  # fmt: skip
    known = ", ".join(f"{n} {a:g} A" for n, a in sorted(amps.items()))
    return Entry(id="current", state="fine", title="Copper is wide enough for the known currents",
                 detail=f"{known}. Other nets have no recorded current.", nets=sorted(amps))  # fmt: skip


def _circuit(origin: Origin) -> Entry:
    if origin.build:
        return Entry(
            id="circuit", state="look", title="The circuit is not proven",
            detail="The rule checks do not show that it does what you asked. Order a few boards "
            "first and test one.",
        )  # fmt: skip
    run = origin.run
    if run is None:
        return Entry(id="circuit", state="look", title="freppy has not checked this circuit",
                     detail="Run a check first.")  # fmt: skip
    if run.status not in ("passed", "failed"):
        return Entry(id="circuit", state="look", title="The check of this circuit did not finish")
    bad = [f for f in run.findings if f.severity == "error" and not f.is_gap
           and f.status in ("open", "fix_failed")]  # fmt: skip
    if bad:
        left = [group[0] for group in faults(bad)]
        return _entry("circuit", "stop", f"The check left {many(len(left), 'open error')}",
                      "; ".join(f.title for f in left[:3]), bad)  # fmt: skip
    count = len(run.unchecked_parts)
    seen = f"{many(count, 'part')} had no datasheet. " if count else ""
    return Entry(id="circuit", state="look", title="The circuit is checked, not proven",
                 detail=f"{seen}Order a few boards first and test one.",
                 refs=run.unchecked_parts)  # fmt: skip


def turn_proof(turned: list[Turn], maker: Maker, file: str) -> list[LayerProof]:
    """The angles that no file can prove, one line for each side of the board."""
    out = []
    for side in ("top", "bottom"):
        mine = [t for t in turned if t.side == side]
        if not mine:
            continue
        open_ = [t.ref for t in mine if t.known != "same" and (side == "bottom" or not t.known)]
        if not open_:
            reason = "each part looks the same after a half turn"
            reason += ", or you compared it" if side == "top" else ""
        elif side == "top":
            reason = f"compare {_named(open_)} with the preview of {maker.title}, pin 1 included"
        else:
            reason = f"confirm {_named(open_)} with the maker; the preview is no proof here"
        out.append(LayerProof(layer=f"Rotation, {side}", file=file, ok=True,
                              compared="turn" if open_ else "list", reason=reason, refs=open_))  # fmt: skip
    return out


def _same_circuit(origin: Origin, filled: Design) -> Entry:
    """Whether the copper joins the pins that the circuit joins."""
    unknown = Entry(id="netlist", state="look", title="Not checked: board against circuit",
                    detail="There is no circuit beside this board to compare it with.")  # fmt: skip
    if origin.plan and origin.machine:
        from ...author.copper import compare
        from ...author.saved import read_plan
        from ...author.toolkit import Toolkit

        try:
            found = compare(read_plan(origin.plan, origin.machine).plan, filled, Toolkit().pairs)
        except (ValueError, KeyError) as exc:
            detail = f"The saved circuit could not be used: {exc}"
            return unknown.model_copy(update={"detail": detail})
        if found:
            return _entry("netlist", "stop", "The board does not have the planned circuit",
                          ". ".join(f.title for f in found[:3]) + ".", found)  # fmt: skip
        return Entry(id="netlist", state="fine", title="The copper joins the pins as planned")
    if origin.project and origin.project.schematic and origin.project.board:
        from ...ingest.netlist import compare_board

        try:
            moved = compare_board(origin.project).moved
        except IngestError as exc:
            return unknown.model_copy(update={"detail": f"The schematic could not be read: {exc}"})
        if moved:
            return Entry(id="netlist", state="stop", refs=sorted({m.ref for m in moved}),
                         title="The board does not have the circuit of the schematic",
                         detail=". ".join(map(str, moved[:3])) + ".")  # fmt: skip
        return Entry(id="netlist", state="fine", title="Pins have the nets of the schematic")
    return unknown


def _maker_limits(design: Design, maker: Maker, machine: Machine | None) -> list[Entry]:
    if machine is None:
        return []
    bad = [f for f in check_machine(design, machine) if f.severity == Severity.error]
    if not bad:
        return [Entry(id="limits", state="fine", title=f"Within the limits of {maker.title}",
                      detail=f"Profile {machine.name}. Poured areas are left to KiCad.")]  # fmt: skip
    return [_entry("limits", "stop", f"{maker.title} cannot make {many(len(bad), 'thing')}",
                   " ".join(f"{f.title}: {f.detail}" for f in bad[:3]), bad)]  # fmt: skip


def _stack(design: Design, copper: list[str]) -> Entry:
    names = []
    for i, layer in enumerate(copper, 1):
        nets = sorted({z.net for z in design.board.zones if layer in z.layers and z.net})
        names.append(f"L{i} {layer}" + (f" ({_named(nets, 3)})" if nets else ""))
    return Entry(
        id="stack", state="look", title=f"Four layers, {design.board.thickness:g} mm thick",
        detail=f"From top to bottom: {'; '.join(names)}. Choose this order and a standard "
        "stack-up on the maker's form.",
    )  # fmt: skip


def ready(
    origin: Origin, filled: Design, files: Files, copper: list[str], proof: Proof, maker: Maker,
    machine: Machine | None, drc: list[Finding] | None, drc_error: str, turned: list[Turn],
) -> list[Entry]:  # fmt: skip
    out = []
    bad = [i for i in proof.layers if not i.ok]
    if bad:
        text = "; ".join(f"{i.layer}: {i.problem}" for i in bad[:4])
        if origin.run:
            text += ". The board file may have changed since the check"
        points = [(i.x, i.y) for i in bad if i.x is not None and i.y is not None]
        refs = sorted({r for i in bad for r in i.refs})
        out.append(Entry(id="proof", state="stop", title="The files do not match the board",
                         detail=text, points=points, refs=refs))  # fmt: skip
    else:
        worst = max((i.difference or 0 for i in proof.layers if i.compared != "outline"), default=0)
        out.append(Entry(id="proof", state="fine", title="The files match the board",
                         detail="Copper, holes, parts list and placement read back, largest "
                         f"difference {worst:.4f} mm."))  # fmt: skip
    out += _drc(drc, drc_error, filled)
    out += _maker_limits(filled, maker, machine)
    out.append(_same_circuit(origin, filled))
    out.append(_currents(origin, filled))
    out.append(_circuit(origin))
    without = [r.ref for r in files.rows if not r.number]
    if without:
        out.append(Entry(id="numbers", state="look", refs=without,
                         title=f"{many(len(without), 'part')} without {_a(maker.number_name)}",
                         detail=f"{_named(without)}. The maker cannot tell which part you mean; "
                         "choose each on the maker's form."))  # fmt: skip
    elif files.rows:
        out.append(
            Entry(id="numbers", state="fine", title=f"Every part has {_a(maker.number_name)}")
        )
    open_turns = [t.ref for t in turned if not t.known and t.side == "top"]
    under = [t.ref for t in turned if t.known != "same" and t.side == "bottom"]
    if open_turns:
        out.append(Entry(id="turns", state="look", refs=open_turns,
                         title=f"Rotation not known to fit for {many(len(open_turns), 'part')}",
                         detail="KiCad and the maker can draw the same part turned differently, "
                         "and then it is soldered on turned. Compare each with the maker's "
                         "preview, and pin 1 with the datasheet of the part."))  # fmt: skip
    if under:
        out.append(Entry(id="turns-bottom", state="look", refs=under,
                         title=f"Rotation not proven for {many(len(under), 'part')} on the bottom",
                         detail="The file has KiCad's own angle. Tools for makers turn bottom parts "
                         "in opposite ways, and a preview has looked right when the angle was "
                         "wrong. Ask the maker to confirm these before they solder."))  # fmt: skip
    if links := wire_links(filled):
        out.append(Entry(id="links", state="look", refs=links,
                         title=f"{many(len(links), 'wire link')} to solder by hand",
                         detail="The board does not work without them."))  # fmt: skip
    if len(copper) == 1:
        side = "top" if copper == ["F.Cu"] else "bottom"
        out.append(Entry(id="one-layer", state="look", title=f"One copper layer, on the {side}",
                         detail="Order one layer. Its holes are not plated."))  # fmt: skip
    elif len(copper) == 4:
        out.append(_stack(filled, copper))
    if files.left_out:
        out.append(Entry(id="left-out", state="look", refs=files.left_out,
                         title=f"{many(len(files.left_out), 'part')} not in the lists",
                         detail=f"{_named(files.left_out)}. Marked in the design as not placed or "
                         "left out of the placement file."))  # fmt: skip
    order = {"stop": 0, "look": 1, "fine": 2}
    return sorted(out, key=lambda e: order[e.state])


class Limit(Model):
    """What one machine cannot make, one line for each kind of problem with its worst place."""

    title: str
    detail: str
    count: int
    refs: list[str] = Field([])
    nets: list[str] = Field([])
    points: list[tuple[float, float]] = Field([])


class MachineResult(Model):
    name: str
    kind: str
    ok: bool
    limits: list[Limit] = Field([])
    warnings: int = 0
    source: str = ""


def _worst(findings: list[Finding]) -> list[Limit]:
    groups: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        groups[f.rule].append(f)
    out = []
    for group in groups.values():
        first = min(group, key=lambda f: _size(f))
        e = _entry("", "stop", "", "", [first])
        out.append(Limit(title=first.title, detail=first.detail, count=len(group), refs=e.refs,
                         nets=e.nets, points=e.points))  # fmt: skip
    return out


def _size(finding: Finding) -> float:
    if re.match(r"They (touch|overlap)", finding.detail):
        return 0
    m = re.search(r"(-?\d+(?:\.\d+)?) mm", finding.detail)
    return float(m[1]) if m else 0


def compare_machines(design: Design, machines: list[Machine]) -> list[MachineResult]:
    out = []
    for machine in machines:
        found = check_machine(design, machine)
        errors = [f for f in found if f.severity == Severity.error]
        out.append(
            MachineResult(name=machine.name, kind=machine.kind, ok=not errors, limits=_worst(errors),
                          warnings=sum(f.severity == Severity.warning for f in found),
                          source=machine.source.source if machine.source else "")
        )  # fmt: skip
    return sorted(out, key=lambda r: (not r.ok, r.kind != "fab", r.name))
