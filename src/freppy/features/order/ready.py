from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from pydantic import Field

from ...author.copper import WIRE_LINK
from ...engine.findings import faults
from ...ingest import IngestError
from ...ingest.netlist import compare_board, read_netlist
from ...ingest.nets import clean_net
from ...machine import check_machine
from ...machine.shapes import inside_outline
from ...models import Design, Finding, Machine, Model, Severity
from ...route.verify import unrouted
from .area import Blob
from .board import Origin
from .copper import joined, nearly
from .files import Files
from .makers import Maker, Row
from .proof import LEAST_GAP, LayerProof, Proof

UNCONNECTED = "drc_unconnected_items"
# Used when no maker is chosen: few makers can etch a smaller gap.
FINE_GAP = 0.1
NAMES = {"jlcpcb": "JLCPCB", "pcbway": "PCBWay", "oshpark": "OSH Park",
         "generic-fab": "Typical board maker", "mill-1-64": "Mill with a 1/64 inch tool",
         "fiber-laser": "Fiber laser"}  # fmt: skip
_NET = re.compile(r"\[([^\[\]]*)\]")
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


@dataclass
class Rules:
    """What KiCad's rule check found, or None and why it did not run."""

    findings: list[Finding] | None
    why: str = ""

    def listed(self, rule: str) -> list[str]:
        """The lines of the note that KiCad's findings carry about hidden faults."""
        note = next((f for f in self.findings or [] if f.rule == rule), None)
        lines = note.detail.splitlines()[2:] if note else []
        return [line.removeprefix("- ") for line in lines]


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


def _excluded_nets(rules: Rules) -> set[str | None]:
    """Nets with an open connection that the user excluded by hand."""
    lines = [x for x in rules.listed("drc_excluded") if x.startswith("Missing connection")]
    return {clean_net(net) for line in lines for net in _NET.findall(line)}


def _open_nets(design: Design, rules: Rules) -> tuple[list[Finding], int, list[str]]:
    """Open connections that KiCad reports, how many wire links close, and nets only freppy sees."""
    links = Counter(
        p.pins[0].net for p in design.parts if p.value == WIRE_LINK and p.pins and p.pins[0].net
    )
    open_, wired = [], 0
    for f in rules.findings or []:
        if f.rule != UNCONNECTED:
            continue
        net = next((loc.net for loc in f.locations if loc.net), None)
        if links[net] > 0:
            links[net] -= 1
            wired += 1
        else:
            open_.append(f)
    known = {loc.net for f in open_ for loc in f.locations} | _excluded_nets(rules)
    return open_, wired, sorted({net for net, *_ in unrouted(design)} - known)


def _routed(design: Design, rules: Rules) -> Entry:
    open_, wired, own = _open_nets(design, rules)
    if open_ or own:
        nets = sorted({loc.net for f in open_ for loc in f.locations if loc.net} | set(own))
        count = many(len(open_), "connection") if open_ else many(len(own), "net")
        detail = f"On {_named(nets)}." if nets else ""
        if own:
            detail += f" Only freppy's own reading finds {_named(own)} open; KiCad does not."
        entry = _entry("unrouted", "stop", f"{count} not routed", detail.strip(), open_)
        return entry.model_copy(update={"nets": nets[:200]})
    skipped = bool(_excluded_nets(rules))
    note = f" KiCad does not know the {many(wired, 'wire link')}." if wired else ""
    if rules.findings is None:
        return Entry(id="unrouted", state="look", title="freppy finds no open net",
                     detail="KiCad could not confirm it.")  # fmt: skip
    return Entry(id="unrouted", state="look" if skipped else "fine",
                 title="Every other net is routed" if skipped else "Every net is routed",
                 detail=f"KiCad and freppy's own reading agree.{note}")  # fmt: skip


def _kinds(findings: list[Finding]) -> str:
    kinds = Counter(f.title for f in findings)
    more = f"; and {len(kinds) - 4} more kinds" if len(kinds) > 4 else ""
    return "; ".join(f"{t} ({n})" for t, n in kinds.most_common(4)) + more


def _drc(rules: Rules, design: Design, words: dict[str, list[Blob]]) -> list[Entry]:
    out = []
    if rules.findings is None:
        out.append(Entry(id="drc", state="stop", title="KiCad's rule check did not run",
                         detail=rules.why))  # fmt: skip
    elif gaps := [f for f in rules.findings if f.is_gap]:
        out.append(_entry("drc", "stop", "KiCad's rule check did not finish", gaps[0].title, gaps))
        rules = replace(rules, findings=None)
    excluded, muted = rules.listed("drc_excluded"), rules.listed("drc_rules_off")
    routed = _routed(design, rules)
    out.append(routed)
    rest = [f for f in rules.findings or [] if f.rule != UNCONNECTED]
    errors = [f for f in rest if f.severity == Severity.error]
    warnings = [f for f in rest if f.severity == Severity.warning]
    if errors:
        out.append(_entry("drc", "stop", f"KiCad's rule check finds {many(len(errors), 'error')}",
                          _kinds(errors), errors))  # fmt: skip
    elif warnings:
        out.append(_entry("drc", "look",
                          f"KiCad's rule check: no errors, {many(len(warnings), 'warning')}",
                          _kinds(warnings), warnings))  # fmt: skip
    elif rules.findings is not None:
        clean = routed.state == "fine" and not excluded and not muted
        out.append(Entry(id="drc", state="fine",
                         title="KiCad's rule check finds nothing" if clean
                         else "KiCad finds no other broken rule"))  # fmt: skip
    if excluded:
        out.append(Entry(id="excluded", state="look", title="You excluded this in KiCad",
                         detail="; ".join(excluded) + "."))  # fmt: skip
    if muted:
        out.append(Entry(id="muted", state="look", title="Your project silences some rules",
                         detail=f"Not checked by KiCad: {', '.join(muted)}."))  # fmt: skip
    if touching := joined(design, words):
        nets = sorted({n for names, _ in touching for n in names})
        text = "; ".join(" and ".join(names[:4]) for names, _ in touching[:4])
        out.append(Entry(id="touching", state="stop", nets=nets[:200],
                         title=f"Copper joins different nets in {many(len(touching), 'place')}",
                         detail=f"{text}. Found by freppy's own reading.",
                         points=[at for _, at in touching][:200]))  # fmt: skip
    return out


def _missing(origin: Origin, filled: Design) -> list[Entry]:
    """Parts that the schematic wants on the board and that have no footprint there."""
    project = origin.project
    if not (project and project.schematic and project.board):
        return []
    try:
        netlist = read_netlist(project)
    except IngestError:
        return []  # The comparison of the nets tells why the schematic could not be read.
    there = {p.ref for p in filled.parts if p.placement}
    gone = [p.ref for p in netlist.parts
            if not p.dnp and p.ref not in netlist.off_board and p.ref not in there]  # fmt: skip
    if not gone:
        return []
    return [Entry(id="missing", state="stop", refs=gone[:200],
                  title=f"{many(len(gone), 'part')} of the schematic not on the board",
                  detail=f"{_named(gone)}. Update the board from the schematic in KiCad, or mark "
                  "them there as not fitted or not on the board.")]  # fmt: skip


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
        return [] if maker.machine else _close(design)
    found = _in_words(check_machine(design, machine), machine)
    bad = [f for f in found if f.severity == Severity.error]
    if not bad:
        return [Entry(id="limits", state="fine", title=f"Within the limits of {maker.title}",
                      detail=f"Checked for {machine_title(machine)}. Poured areas are left to KiCad.")]  # fmt: skip
    return [_entry("limits", "stop", f"{maker.title} cannot make {many(len(bad), 'thing')}",
                   " ".join(f"{f.title}: {f.detail}" for f in bad[:3]), bad)]  # fmt: skip


def _close(design: Design) -> list[Entry]:
    found = nearly(design, FINE_GAP)
    if not found:
        return []
    least = max(found[0][0], 0)
    small = [f for f in found if f[0] < LEAST_GAP]
    shown = small or found
    where = many(len(shown), "place")
    return [Entry(
        id="close", state="stop" if small else "look",
        title=f"Different nets are less than {LEAST_GAP if small else FINE_GAP:g} mm apart in {where}",
        detail=f"The smallest gap is {least:.3f} mm. "
        + ("Such copper can touch on the finished board." if small else
           "Ask your maker whether they can make it."),
        nets=sorted({n for _, nets, _ in shown for n in nets})[:200],
        points=[at for *_, at in shown][:200],
    )]  # fmt: skip


def pieces(design: Design) -> int:
    """Separate boards in the outline; a loop inside another one is a cutout."""
    loops = [np.array(loop, float) for loop in design.board.outline if len(loop) > 2]
    edges = [np.hstack([a, np.roll(a, -1, 0)]) for a in loops]
    return sum(
        sum(bool(inside_outline(e, *map(np.atleast_1d, a[0]))[0])
            for j, e in enumerate(edges) if j != i) % 2 == 0
        for i, a in enumerate(loops)
    )  # fmt: skip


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
    machine: Machine | None, rules: Rules, turned: list[Turn], words: dict[str, list[Blob]],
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
    out += _drc(rules, filled, words)
    out += _missing(origin, filled)
    out += _maker_limits(filled, maker, machine)
    out.append(_same_circuit(origin, filled))
    out.append(_currents(origin, filled))
    out.append(_circuit(origin))
    without = [r.ref for r in files.rows if not r.number]
    known = [f"{r.ref} ({r.mpn})" if r.mpn else r.ref for r in files.rows if not r.number]
    if without:
        out.append(Entry(id="numbers", state="look", refs=without,
                         title=f"{many(len(without), 'part')} without {_a(maker.number_name)}",
                         detail=f"{_named(known)}. The maker cannot tell which part you mean; "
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
    if files.values:
        named = [f"{r} ({a}, on the board {b})" for r, (a, b) in files.values.items()]
        out.append(Entry(id="values", state="look", refs=list(files.values),
                         title=f"{many(len(named), 'part')} with another value on the board",
                         detail=f"{_named(named)}. The parts list has the value of the schematic."))  # fmt: skip
    if partly := sorted({r for i in proof.layers for r in i.partly}):
        out.append(Entry(id="mask", state="look", refs=partly,
                         title=f"Solder mask covers a part of pads of {many(len(partly), 'part')}",
                         detail=f"{_named(partly)}. Some footprints want this. If yours do not, "
                         "look at the mask clearance in KiCad's board setup."))  # fmt: skip
    if texts := [i.layer for i in proof.layers if i.text]:
        out.append(Entry(id="copper-text", state="look", title="There is text drawn in copper",
                         detail=f"On {_named(texts)}. freppy holds no such text, so it is not "
                         "compared. It touches no copper of a net. Read it in the maker's preview."))  # fmt: skip
    if (count := pieces(filled)) > 1:
        out.append(Entry(id="pieces", state="look", title=f"The outline has {count} separate pieces",
                         detail="The maker may take them as a panel or as several designs, and ask "
                         "or charge more. Tell the maker what you want."))  # fmt: skip
    if len(copper) == 1:
        side = "top" if copper == ["F.Cu"] else "bottom"
        out.append(Entry(id="one-layer", state="look", title=f"One copper layer, on the {side}",
                         detail="Order one layer. Its holes are not plated."))  # fmt: skip
    elif len(copper) == 4:
        out.append(_stack(filled, copper))
    if files.left_out:
        why: dict[str, list[str]] = defaultdict(list)
        for ref, reason in files.left_out.items():
            why[reason].append(ref)
        out.append(Entry(id="left-out", state="look", refs=list(files.left_out),
                         title=f"{many(len(files.left_out), 'part')} not in the lists",
                         detail=" ".join(f"{_named(refs)}: {reason}." for reason, refs in why.items())))  # fmt: skip
    if files.twice:
        # The placement file counts upwards, the board file downwards.
        places = [(r.x, -r.y) for r in files.twice.values()]
        alike = [f"{r.ref} ({r.package or r.value} at {x:.1f}, {y:.1f} mm)"
                 for r, (x, y) in zip(files.twice.values(), places, strict=True)]
        out.append(Entry(id="twice", state="stop", refs=list(files.twice),
                         points=places, title="Parts share a reference",
                         detail=f"{_named(alike)}. The maker cannot tell them apart. Give "
                         "each its own reference in KiCad."))  # fmt: skip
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
    title: str
    layers: int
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


def _maker_name(machine: Machine) -> str:
    base = re.sub(r"-\d+layer$", "", machine.name)
    return NAMES.get(base, base)


def machine_title(machine: Machine) -> str:
    return f"{_maker_name(machine)}, {many(machine.max_layers, 'layer')}"


def _in_words(findings: list[Finding], machine: Machine) -> list[Finding]:
    """The same findings with the name that people know instead of the profile's."""

    def said(text: str) -> str:
        text = text.replace(f"{machine.name} makes", "this profile makes")
        return text.replace(machine.name, _maker_name(machine))

    return [f.model_copy(update={"title": said(f.title), "detail": said(f.detail)})
            for f in findings]  # fmt: skip


def compare_machines(design: Design, machines: list[Machine]) -> list[MachineResult]:
    out = []
    for machine in machines:
        found = _in_words(check_machine(design, machine), machine)
        errors = [f for f in found if f.severity == Severity.error]
        out.append(
            MachineResult(name=machine.name, title=machine_title(machine),
                          layers=machine.max_layers, kind=machine.kind, ok=not errors, limits=_worst(errors),
                          warnings=sum(f.severity == Severity.warning for f in found),
                          source=machine.source.source if machine.source else "")
        )  # fmt: skip
    return sorted(out, key=lambda r: (not r.ok, r.kind != "fab", r.name))
