from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field, replace

from ...author.ampacity import is_light
from ...author.copper import WIRE_LINK
from ...models import Design, Node
from ...route import unrouted
from .context import Context, with_planes
from .state import State
from .wiring import Wiring, islands, ripped

Link = tuple[str, Node, Node]
# No new attempt starts after this many seconds; one attempt may still take longer.
PATIENCE = 0.35
LIMIT = 2.0
# How far around an open link other nets may be taken out to make room.
AROUND_MM = 2.0
MOST_IN_WAY = 3
HAIR_MM = 0.002


@dataclass
class Routed:
    state: State
    missing: list[Link] = field(default_factory=list)
    nets: set[str] = field(default_factory=set)
    narrow: list[str] = field(default_factory=list)


def missing_links(state: State) -> list[Link]:
    # Thinner by a hair, because KiCad does not join a track that only touches.
    thin = [t.model_copy(update={"width": t.width - HAIR_MM}) for t in state.board.tracks]
    return unrouted(with_planes(state.with_board(tracks=thin).design))


def reroute(
    state: State, nets: Collection[str], ctx: Context, *, patience: float = PATIENCE,
    others: bool = True, limit: float = LIMIT,
) -> Routed:  # fmt: skip
    """Close the open links of these nets.

    First with all other copper as it is. If that fails the nets themselves are laid again, and
    then the nets that stand in the way as well. The attempt with the fewest open links wins, and
    of equal ones the first, because it changed the least.
    """
    began = time.monotonic()
    nets = set(nets) - state.open
    asked = [m for m in missing_links(state) if m[0] in nets]
    if not asked:
        return Routed(state)
    best = _once(state, {m[0] for m in asked}, ctx, limit)
    tried = {frozenset(best.nets)}
    fresh = {m[0] for m in best.missing}
    while best.missing and time.monotonic() - began < patience:
        fresh |= {m[0] for m in best.missing}
        if frozenset(fresh) in tried:
            if not others:
                break
            more = _crossing(best.state.design, best.missing, fresh) - state.open
            if not more:
                break
            fresh |= more
        tried.add(frozenset(fresh))
        bare = ripped(drop_links(best.state, fresh), fresh)
        trial = _once(bare, fresh, ctx, limit, wire_links=time.monotonic() - began < patience / 2)
        trial.nets |= best.nets
        if len(trial.missing) < len(best.missing):
            best = trial
    return best


def _crossing(design: Design, missing: list[Link], known: Collection[str]) -> set[str]:
    """The nets with most copper around the first open links."""
    spots = {}
    for pad in design.board.pads:
        spots.setdefault((pad.ref, pad.number), (pad.x, pad.y))
    length: dict[str, float] = defaultdict(float)
    for _, a, b in missing[:4]:
        (ax, ay), (bx, by) = spots[a.ref, a.pin], spots[b.ref, b.pin]
        x0, x1 = min(ax, bx) - AROUND_MM, max(ax, bx) + AROUND_MM
        y0, y1 = min(ay, by) - AROUND_MM, max(ay, by) + AROUND_MM
        for t in design.board.tracks:
            if t.net and t.net not in known and max(t.x1, t.x2) > x0 and min(t.x1, t.x2) < x1 and (
                max(t.y1, t.y2) > y0 and min(t.y1, t.y2) < y1
            ):
                length[t.net] += math.dist((t.x1, t.y1), (t.x2, t.y2))
    return set(sorted(length, key=lambda n: (-length[n], n))[:MOST_IN_WAY])


def _once(state: State, nets: set[str], ctx: Context, limit: float, wire_links: bool = False) -> Routed:
    narrow: list[str] = []
    if ctx.widths.keys() & nets:
        state, narrow = _wide(state, nets, ctx, limit)
    links = wire_links and ctx.machine.max_layers == 1
    bodies = [f.box_at(state.place(r)) for r, f in state.frames.items()] if links else []
    done = ctx.toolkit.route(
        with_planes(state.design), ctx.router, nets=sorted(nets), timeout=limit,
        jumpers=links, bodies=bodies, own_gaps=ctx.gaps,
    )
    state = _taken(state, done.design, ctx)
    left = [m for m in missing_links(state) if m[0] in nets]
    return Routed(state, left, set(nets), narrow)


def _taken(state: State, routed: Design, ctx: Context) -> State:
    """The state with the router's new copper; everything that was there keeps its identity."""
    board, new = state.board, routed.board
    n, k = len(board.tracks), len(board.vias)
    if new.tracks[:n] != board.tracks or new.vias[:k] != board.vias:
        raise RuntimeError("the router changed copper that it was told to keep")
    state = _pruned(state, new.tracks[n:], new.vias[k:])
    known = {p.ref for p in state.design.parts}
    links = [p for p in routed.parts if p.ref not in known]
    if not links:
        return state
    refs = {p.ref for p in links}
    extra = {n.name: [x for x in n.nodes if x.ref in refs] for n in routed.nets}
    design = state.design.model_copy(update={
        "parts": [*state.design.parts, *links],
        "nets": [
            n.model_copy(update={"nodes": [*n.nodes, *extra[n.name]]}) if extra.get(n.name) else n
            for n in state.design.nets
        ],
        "board": state.board.model_copy(
            update={"pads": [*state.board.pads, *(p for p in new.pads if p.ref in refs)]}
        ),
    })  # fmt: skip
    return replace(state, design=design).extended(ctx.yard)


def _pruned(state: State, tracks: list, vias: list) -> State:
    """Add new copper, but not the pieces of it that lead nowhere."""
    if not tracks and not vias:
        return state
    n, k = len(state.board.tracks), len(state.board.vias)
    state = state.with_board(tracks=[*state.board.tracks, *tracks], vias=[*state.board.vias, *vias])
    wiring = Wiring(state.design, {t.net for t in (*tracks, *vias)})
    wiring.kept = {("track", i) for i in range(n)} | {("via", i) for i in range(k)}
    loose = [
        i for i, s in enumerate(wiring.shapes)
        if s.kind in ("track", "via") and (s.kind, s.index) not in wiring.kept and wiring.dead(i)
    ]
    wiring.remove((wiring.shapes[i].kind, wiring.shapes[i].index) for i in loose)
    return wiring.result(state)


def _wide(state: State, nets: set[str], ctx: Context, limit: float) -> tuple[State, list[str]]:
    """Join the pins that carry a known current with tracks that are wide enough for it.

    Pieces of the net that carry next to nothing get names of their own for this, so that the
    ordinary routing can reach them with thin tracks.
    """
    design, plan = with_planes(state.design), ctx.plan
    renamed: dict[tuple[str, int], str] = {}
    widths = {}
    for net, pieces in islands(design, ctx.widths.keys() & nets).items():
        heavy = [
            any(s.kind == "pad" and _heavy(plan, net, s.ref, s.pin) for s in piece) for piece in pieces
        ]
        if sum(heavy) < 2:
            continue
        widths[net] = ctx.widths[net]
        for k, (piece, strong) in enumerate(zip(pieces, heavy, strict=True)):
            if not strong:
                renamed |= {(s.kind, s.index): f"{net}~{k}" for s in piece}
    if not widths:
        return state, []
    board = design.board

    def named(kind: str, items: list) -> list:
        return [
            x.model_copy(update={"net": renamed[kind, i]}) if (kind, i) in renamed else x
            for i, x in enumerate(items)
        ]

    apart = design.model_copy(update={"board": board.model_copy(update={
        "pads": named("pad", board.pads), "tracks": named("track", board.tracks),
        "vias": named("via", board.vias),
    })})  # fmt: skip
    done = ctx.toolkit.route(
        apart, ctx.router, nets=sorted(widths), widths=widths, timeout=limit, own_gaps=ctx.gaps
    )
    n, k = len(board.tracks), len(board.vias)
    narrow = [f.locations[0].net for f in done.findings if f.rule == "route.narrow" and f.locations]
    return _pruned(state, done.design.board.tracks[n:], done.design.board.vias[k:]), narrow


def _heavy(plan, net: str, ref: str, pin: str) -> bool:
    if plan.part(ref) is None or (ref, pin) not in plan.nets.get(net, ()):
        return False
    return not is_light(plan, net, ref, pin)


def drop_links(state: State, nets: Collection[str]) -> State:
    """Without the wire links of these nets, except locked ones."""
    owner = {p.ref: p.net for p in state.board.pads}
    gone = {
        p.ref for p in state.design.parts
        if p.value == WIRE_LINK and owner.get(p.ref) in nets and p.ref not in state.locked
    }
    return state.without(gone) if gone else state

