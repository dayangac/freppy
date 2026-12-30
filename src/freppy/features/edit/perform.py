from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass, field, replace

from ...author.copper import INNER
from ...author.edge import outline_problem, rounded
from ...author.plan import Plan
from ...author.planes import set_planes
from ...author.pour import pour
from ...models import Outline, Pad, Part, Placement, Severity
from ...parts import PartError, load_part
from .context import Context, ring_of
from .frames import place_of
from .judge import pour_faults
from .ops import AddHole, Arrange, DropHole, Edge, Flip, Lock, Move, Rip, Route, Turn, Unlock
from .reroute import PATIENCE, drop_links, missing_links, reroute
from .state import State
from .wiring import branches_of, cut_out, in_the_way, nets_of, past_edge, ripped, stitches

HOLES = {
    "M2": "MountingHole:MountingHole_2.2mm_M2", "M2.5": "MountingHole:MountingHole_2.7mm_M2.5",
    "M3": "MountingHole:MountingHole_3.2mm_M3", "M4": "MountingHole:MountingHole_4.3mm_M4",
    "M5": "MountingHole:MountingHole_5.3mm_M5",
}  # fmt: skip
PLACING = (Move, Turn, Flip, Arrange)


class Refused(ValueError):
    """An operation that cannot be done, in words for the user."""


@dataclass
class Done:
    state: State
    says: str
    notes: list[str] = field(default_factory=list)


def is_hole(state: State, ref: str) -> bool:
    pads = [p for p in state.board.pads if p.ref == ref]
    return bool(pads) and all(p.drill and not p.plated for p in pads)


def _known(state: State, refs: Collection[str]) -> list[str]:
    refs = list(dict.fromkeys(refs))
    if lost := [r for r in refs if r not in state.frames]:
        raise Refused(f"There is no part {lost[0]} on this board")
    return refs


def places_for(state: State, op: Move | Turn | Flip | Arrange) -> dict[str, Placement]:
    """Where an operation puts its parts."""
    refs = _known(state, op.poses if isinstance(op, Arrange) else op.refs)
    if held := [r for r in refs if r in state.locked]:
        raise Refused(f"{', '.join(held[:5])} {'is' if len(held) == 1 else 'are'} locked")
    frames, now = state.frames, {r: state.place(r) for r in refs}
    if isinstance(op, Arrange):
        return {r: place_of(op.poses[r]) for r in refs}
    if isinstance(op, Move):
        return {
            r: at.model_copy(update={"x": round(at.x + op.dx, 6), "y": round(at.y + op.dy, 6)})
            for r, at in now.items()
        }
    if isinstance(op, Flip):
        return {r: frames[r].flipped(at) for r, at in now.items()}
    about = None
    if len(refs) > 1:
        boxes = [frames[r].box_at(at) for r, at in now.items()]
        about = ((min(b[0] for b in boxes) + max(b[2] for b in boxes)) / 2,
                 (min(b[1] for b in boxes) + max(b[3] for b in boxes)) / 2)  # fmt: skip
    return {r: frames[r].turned(at, op.angle, about) for r, at in now.items()}


ONE_SIDE = "This board has copper on one side only, so a part cannot go to the other side"


def placed(state: State, to: dict[str, Placement], ctx: Context) -> tuple[State, set[str]]:
    """Parts at new places, without the tracks that led to them or that they now stand on."""
    refs = to.keys()
    keys, nets = branches_of(state.design, refs)
    nets |= nets_of(state.design, keys)
    state = cut_out(state, keys).moved(to)
    return _cleared(state, refs, ctx, nets)


def _cleared(state: State, refs: Collection[str], ctx: Context, nets: set[str]) -> tuple[State, set[str]]:
    keys = in_the_way(state.design, refs, ctx)
    nets |= nets_of(state.design, keys)
    return cut_out(state, keys), nets


def perform(state: State, op, ctx: Context) -> Done:
    if isinstance(op, Lock | Unlock):
        refs = set(_known(state, op.refs))
        locked = state.locked | refs if isinstance(op, Lock) else state.locked - refs
        return Done(replace(state, locked=locked), f"{_names(op.refs)} {op.kind}ed")
    if isinstance(op, Flip) and ctx.machine.max_layers == 1:
        raise Refused(ONE_SIDE)
    if isinstance(op, PLACING):
        to = {r: at for r, at in places_for(state, op).items() if at != state.place(r)}
        fresh = isinstance(op, Arrange) and op.fresh
        if not to and not fresh:
            return Done(state, "Nothing moved")
        verb = {"move": "moved", "turn": "turned", "flip": "flipped", "arrange": "placed"}[op.kind]
        says = getattr(op, "note", "") or f"{_names(to)} {verb}"
        bare, nets = placed(state, to, ctx)
        if fresh:
            nets |= {p.net for p in state.board.pads if p.net and p.ref in op.poses}
            held = _held(state)
            bare = ripped(drop_links(bare, nets - state.open - held), nets - state.open - held)
        return _finish(bare, nets, ctx, says, areas=fresh)
    if isinstance(op, Rip):
        _net(state, op.net)
        bare = ripped(drop_links(state, {op.net}), {op.net})
        return Done(replace(bare, open=bare.open | {op.net}), f"Tracks of {op.net} deleted")
    if isinstance(op, Route):
        return _route(state, op, ctx)
    if isinstance(op, AddHole):
        return _add_hole(state, op, ctx)
    if isinstance(op, DropHole):
        if op.ref not in state.frames or not is_hole(state, op.ref):
            raise Refused(f"{op.ref} is not a mounting hole")
        if op.ref in state.locked:
            raise Refused(f"{op.ref} is locked")
        return _finish(state.without({op.ref}), set(), ctx, f"{op.ref} removed")
    return _edge(state, op, ctx)


def _held(state: State) -> set[str]:
    """Nets whose parts are all locked."""
    free = {p.net for p in state.board.pads if p.net and p.ref not in state.locked}
    return {p.net for p in state.board.pads if p.net} - free


def _names(refs: Collection[str]) -> str:
    refs = list(refs)
    return ", ".join(refs) if len(refs) < 6 else f"{len(refs)} parts"


def _net(state: State, name: str) -> None:
    if not any(p.net == name for p in state.board.pads):
        raise Refused(f"There is no net {name} on this board")


def _finish(
    bare: State, nets: set[str], ctx: Context, says: str, *, patience: float = PATIENCE,
    areas: bool = False,
) -> Done:  # fmt: skip
    began = time.monotonic()
    notes = []
    done = reroute(bare, nets, ctx, patience=patience)
    state = done.state
    # What had no way before may have one now.
    quick = not done.missing and time.monotonic() - began < patience / 2
    if quick and (older := {m[0] for m in missing_links(state)} - state.open):
        again = reroute(state, older, ctx, patience=0, others=False)
        if len(again.missing) < len(missing_links(state)):
            state, done.nets = again.state, done.nets | again.nets
    if beside := sorted(done.nets - nets):
        notes.append(f"Also routed again to make room: {', '.join(beside)}")
    state, note = lay_areas(state, ctx, areas)
    return Done(state, says, notes + ([note] if note else []))


def _route(state: State, op: Route, ctx: Context) -> Done:
    if op.net is None:
        state = replace(state, open=frozenset())
        nets = {m[0] for m in missing_links(state)}
        if not nets:
            return Done(state, "Nothing is open")
        return _finish(state, nets, ctx, "Open nets routed", patience=4 * PATIENCE)
    _net(state, op.net)
    bare = ripped(drop_links(state, {op.net}), {op.net})
    bare = replace(bare, open=bare.open - {op.net})
    return _finish(bare, {op.net}, ctx, f"{op.net} routed again", patience=4 * PATIENCE)


def _add_hole(state: State, op: AddHole, ctx: Context) -> Done:
    source = HOLES[op.size]
    try:
        shape = load_part(source)
    except (PartError, OSError) as e:
        raise Refused(f"The footprint of this hole was not found: {e}") from None
    taken = {p.ref for p in state.design.parts} | {p.ref for p in state.board.pads}
    ref = next(f"H{n}" for n in range(1, 10_000) if f"H{n}" not in taken)
    at = Placement(x=round(op.x, 6), y=round(op.y, 6))
    part = Part(ref=ref, value=op.size, footprint=source, placement=at)
    pads: list[Pad] = [
        p.model_copy(update={"ref": ref, "x": round(p.x + at.x, 6), "y": round(p.y + at.y, 6)})
        for p in shape.pads
    ]
    design = state.design.model_copy(update={
        "parts": [*state.design.parts, part],
        "board": state.board.model_copy(update={"pads": [*state.board.pads, *pads]}),
    })  # fmt: skip
    added = replace(state, design=design).extended(ctx.yard)
    bare, nets = _cleared(added, {ref}, ctx, set())
    return _finish(bare, nets, ctx, f"{ref} added, {op.size}")


def _fitted(state: State, outline: Outline) -> list[tuple[float, float]]:
    boxes = [f.box_at(state.place(ref)) for ref, f in state.frames.items()]
    boxes += [
        (min(t.x1, t.x2) - t.width / 2, min(t.y1, t.y2) - t.width / 2,
         max(t.x1, t.x2) + t.width / 2, max(t.y1, t.y2) + t.width / 2) for t in state.board.tracks
    ]  # fmt: skip
    boxes += [
        (v.x - v.size / 2, v.y - v.size / 2, v.x + v.size / 2, v.y + v.size / 2)
        for v in state.board.vias
    ]
    if not boxes:
        raise Refused("There is nothing to fit the edge to")
    m = outline.margin
    return rounded(round(min(b[0] for b in boxes) - m, 3), round(min(b[1] for b in boxes) - m, 3),
                   round(max(b[2] for b in boxes) + m, 3), round(max(b[3] for b in boxes) + m, 3),
                   min(outline.corner, m))  # fmt: skip


def _edge(state: State, op: Edge, ctx: Context) -> Done:
    if problem := outline_problem(op.outline):
        raise Refused(problem[0].upper() + problem[1:])
    fit = op.outline.shape == "fit"
    ring = _fitted(state, op.outline) if fit else ring_of(op.outline, op.x, op.y)
    # Cut-outs stay where they are.
    new = state.with_board(outline=[ring, *state.board.outline[1:]])
    if len(new.board.layers) > 2:
        def inner(zone):
            return set(zone.layers) <= set(INNER) and not zone.keepout

        planes = [z for z in set_planes(new.design, ctx.machine).board.zones if inner(z)]
        new = new.with_board(zones=[*(z for z in new.board.zones if not inner(z)), *planes])
    keys = past_edge(new.design, ctx.edge)
    nets = nets_of(new.design, keys)
    return _finish(cut_out(new, keys), nets, ctx, "Board edge changed", areas=True)


def lay_areas(state: State, ctx: Context, again: bool = False) -> tuple[State, str]:
    """Lay the copper areas again if they no longer hold. Tracks stay as they are."""
    if not state.poured:
        return state, ""
    zones = [z for z in state.board.zones if _is_pour(z)]
    if zones and not again and not _stale(state, zones, ctx):
        return state, ""
    nets = {z.net for z in zones}
    lone = stitches(state.design, nets) if nets else set()
    bare = state.with_board(
        zones=[z for z in state.board.zones if not _is_pour(z)],
        vias=[v for i, v in enumerate(state.board.vias) if i not in lone],
    )
    plan = ctx.plan or _netlist(state)
    design, _ = pour(plan, bare.design, ctx.machine)
    if design is bare.design:
        return bare, "The ground area does not fit now and was left out" if zones else ""
    filled = bare.with_board(zones=design.board.zones, vias=design.board.vias)
    if _errors(filled, ctx) - _errors(bare, ctx) or pour_faults(filled, ctx):
        return bare, "The ground area does not fit now and was left out" if zones else ""
    lost = sorted(areas_of(state) - areas_of(filled))
    if lost:
        gone = ", ".join(layer for _, layer in lost)
        return filled, f"The ground area was laid again, but no longer fits on {gone}"
    return filled, "The ground area was laid again"


def areas_of(state: State) -> set[tuple[str, str]]:
    return {(z.net, layer) for z in state.board.zones if _is_pour(z) for layer in z.layers}


def _netlist(state: State) -> Plan:
    nets = {n.name: [(x.ref, x.pin) for x in n.nodes] for n in state.design.nets}
    return Plan(title=state.design.name, parts=[], nets=nets)


def _is_pour(zone) -> bool:
    return bool(zone.net) and not zone.keepout and not set(zone.layers) & set(INNER)


def _errors(state: State, ctx: Context) -> set[str]:
    found = [*ctx.toolkit.machine_check(state.design, ctx.machine),
             *ctx.toolkit.field_check(state.design, ctx.machine)]  # fmt: skip
    return {f.id for f in found if f.severity == Severity.error}


def _stale(state: State, zones: list, ctx: Context) -> bool:
    for z in zones:
        xs, ys = zip(*z.polygon, strict=True)
        # The area of a heat tab belongs under its pad.
        if z.solid and not any(
            p.net == z.net and min(xs) <= p.x <= max(xs) and min(ys) <= p.y <= max(ys)
            for p in state.board.pads
        ):
            return True
    return bool(pour_faults(state, ctx))
