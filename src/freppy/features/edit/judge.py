from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

from ...author.ampacity import thin_copper
from ...author.copper import INNER, WIRE_LINK, compare, wrong_layers
from ...author.gaps import crowded
from ...author.labels import under_parts
from ...author.planes import split_planes
from ...author.pour import Ground, inset
from ...author.raster import pieces_of
from ...engine.fills import without_fills
from ...engine.outlines import crosses_itself
from ...machine.shapes import close_pairs
from ...models import Design, Finding, Location, Node, Severity
from .context import Context, ms
from .reroute import missing_links
from .rules import Wish, broken
from .state import State
from .wiring import stitches

# These say again what the list of open links says.
OPEN = {"author.copper-open", "frep_unconnected", "route.unrouted"}
SAME = {"frep_short": "machine.gap", "frep_clearance": "machine.gap",
        "frep_outline": "machine.edge", "frep_edge_clearance": "machine.edge"}  # fmt: skip


@dataclass
class Verdict:
    findings: list[Finding] = field(default_factory=list)
    missing: list[tuple[str, Node, Node]] = field(default_factory=list)
    ms: float = 0
    stale: bool = False
    # False while the slow checks of widths and copper areas are still to come.
    whole: bool = True

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.error]

    @property
    def finished(self) -> bool:
        return not self.missing and not self.errors and not self.stale and self.whole


def found(rule: str, title: str, detail: str = "", key: str = "", refs=(), severity=Severity.error,
          net: str | None = None, at: tuple[float, float] | None = None) -> Finding:  # fmt: skip
    x, y = at or (None, None)
    spots = [Location(ref=r, net=net) for r in refs] or ([Location(net=net)] if net else [])
    if at:
        spots.append(Location(x=x, y=y, net=net))
    return Finding(id=f"{rule}-{key}" if key else rule, rule=rule, severity=severity, title=title,
                   detail=detail, locations=spots)  # fmt: skip


def overlaps(state: State) -> list[Finding]:
    yards = [y for ref, f in state.frames.items() if (y := f.yard_at(state.place(ref)))]
    pairs = close_pairs(yards, 1e-9, lambda a, b: a.ref != b.ref)
    return [
        found("edit.overlap", f"{a} and {b} overlap", key=f"{a}-{b}", refs=(a, b))
        for a, b in sorted((yards[i].ref, yards[j].ref) for i, j, _ in pairs)
    ]


def edge_faults(design: Design) -> list[Finding]:
    loops = design.board.outline
    if not loops or any(len(p) < 3 for p in loops):
        return [found("edit.edge", "The board edge is not closed")]
    if len(loops[0]) <= 500 and crosses_itself(loops[0]):
        return [found("edit.edge", "The board edge crosses itself")]
    return []


def shape_check(state: State, ctx: Context, wishes: list[Wish]) -> list[Finding]:
    """Everything that is fast enough to be asked while a part is dragged."""
    # KiCad fills an area again around new copper, so an old fill touches nothing.
    design = without_fills(state.design) if state.stale else state.design
    every = [*ctx.toolkit.machine_check(design, ctx.machine)]
    seen = {(f.rule, _spots(f)) for f in every}
    for f in ctx.toolkit.field_check(design, ctx.machine):
        if (SAME.get(f.rule, f.rule), _spots(f)) not in seen:
            every.append(f)
    if ctx.machine.max_layers == 1:
        every = [f for f in every if not _joined_by_wire(f, design)]
        if wrong_layers(design, ctx.machine):
            every.append(found("edit.sides", "This board has copper on one side only",
                               "It has tracks, vias or pads on the other side.", "sides", ()))  # fmt: skip
    every += crowded(design, ctx.gaps, ctx.toolkit.pairs)
    return [*edge_faults(design), *overlaps(state), *broken(state, wishes), *every]


def _joined_by_wire(f: Finding, design: Design) -> bool:
    """The field sees no wires; the list of open links does."""
    linked = {p.pins[0].net for p in design.parts if p.value == WIRE_LINK and p.pins}
    nets = {s.net for s in f.locations if s.net}
    return f.rule in OPEN and bool(nets) and nets <= linked


def _spots(f: Finding) -> frozenset:
    return frozenset((s.ref, s.pin, s.net) for s in f.locations)


def judge(state: State, ctx: Context, wishes: list[Wish], *, slow: bool = True) -> Verdict:
    """What stands between this board and a finished one."""
    began = time.perf_counter()
    design = state.design
    missing = missing_links(state)
    every = shape_check(state, ctx, wishes)
    if ctx.plan:
        every += compare(ctx.plan, design, ctx.toolkit.pairs)
        every += under_parts(ctx.plan, design)
    every += state.kicad
    open_nets = {m[0] for m in missing}
    kept = []
    for f in every:
        if f.rule in OPEN:
            nets = {s.net for s in f.locations if s.net}
            if nets <= open_nets and nets:
                continue
        if f.rule == "frep_zone_fill" or f.severity == Severity.info:
            continue
        kept.append(f)
    same: Counter[str] = Counter()
    for net, a, b in missing:
        key = f"{net}-{a.ref}.{a.pin}-{b.ref}.{b.pin}"
        same[key] += 1
        kept.append(found("edit.open", f"{net} is open", f"No copper joins {a.ref}.{a.pin} to "
                          f"{b.ref}.{b.pin}.", key if same[key] == 1 else f"{key}-{same[key]}",
                          (a.ref, b.ref), net=net))  # fmt: skip
    if slow:
        if ctx.widths:
            thin = thin_copper(ctx.plan, design, ctx.machine, ctx.toolkit)
            kept += [f for f in thin if f.id.removeprefix("author.thin-copper-") not in open_nets]
        if len(design.board.layers) > 2:
            kept += split_planes(design, ctx.machine)
        kept += pour_faults(state, ctx)
    unique = list({f.id: f for f in kept}.values())
    order = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}
    unique.sort(key=lambda f: order[f.severity])
    return Verdict(unique, missing, ms(time.perf_counter() - began), state.stale, slow or not has_slow(state, ctx))


def has_slow(state: State, ctx: Context) -> bool:
    return bool(ctx.widths) or len(state.board.layers) > 2 or any(z.net for z in state.board.zones)


def pour_faults(state: State, ctx: Context) -> list[Finding]:
    """Copper areas that would leave a pad on a single thermal spoke, or on nothing."""
    if ctx.areas_seen[0] is not state.design:
        ctx.areas_seen = state.design, tuple(_pour_faults(state, ctx))
    return list(ctx.areas_seen[1])


def _pour_faults(state: State, ctx: Context) -> list[Finding]:
    board = state.board
    zones = [
        z for z in board.zones
        if z.net and not z.keepout and not z.solid and not z.filled and not set(z.layers) & set(INNER)
    ]  # fmt: skip
    if not zones or len(board.outline) != 1:
        return []
    frame = inset(board, ctx.machine)
    if frame is None:
        return []
    names = sorted({n for z in zones for n in z.layers})
    ground = Ground(state.design, ctx.machine, frame, names)
    faults = []
    lone = stitches(state.design, {z.net for z in zones})
    solid = [z for z in board.zones if z.solid and z.net]
    for z in solid:
        xs, ys = zip(*z.polygon, strict=True)
        for n in set(z.layers) & set(names):
            c = ground.clear
            ground.cuts[n].append((min(xs) - c, min(ys) - c, max(xs) + c, max(ys) + c))
    for net in sorted({z.net for z in zones}):
        spots = [(board.vias[i].x, board.vias[i].y) for i in lone if board.vias[i].net == net]
        spots = [s for s in spots if ground.grid.cell(*s)]
        for layer in sorted({n for z in zones if z.net == net for n in z.layers}):
            pieces = pieces_of(ground.free(layer, net))
            if not ground.holds(layer, net, pieces, spots):
                faults.append(found("edit.pour", f"The {net} area on {layer} does not hold",
                                    "A pad would hang on one thermal spoke, or a piece would join "
                                    "nothing.", f"{net}-{layer}", net=net))  # fmt: skip
    return faults
