from __future__ import annotations

import dataclasses
import json
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from ...author.copper import WIRE_LINK
from ...author.edge import size_of
from ...author.toolkit import Toolkit
from ...export.source import board_path
from ...models import Design, Machine, Outline
from ..edit.context import Context, gaps_in_file
from ..edit.ops import Edge, Move
from ..edit.perform import _cleared, _finish, is_hole, perform, placed
from ..edit.reroute import missing_links
from ..edit.save import _write
from ..edit.session import Session
from ..edit.state import State
from ..finish.rules import read_rules
from ..swap.make import as_drawn
from .builds import AROUND, STEPS
from .model import Way

PATIENCE = 8.0
GROW = (2, 4, 6, 10, 15, 20)


@dataclass(frozen=True)
class Widened:
    """A router that lays nets as wide as their net class says, where there is room."""

    inner: object
    widths: tuple[tuple[str, float], ...]

    def __call__(self, design, machine, **options):
        nets = options.get("nets")
        own = {n: w for n, w in self.widths if nets is None or n in nets}
        return self.inner(design, machine, **{"widths": own} | options if own else options)


@dataclass(frozen=True)
class Change:
    id: str
    way: Way
    refs: tuple[str, ...] = ()
    to: tuple[tuple[str, float, float, float], ...] = ()
    grow: tuple[float, float] = (0, 0)
    layers: int | None = None
    grown: float = 0


class OwnBoard:
    """A board file of the user, with what is known about its limits."""

    def __init__(self, design: Design, machine: Machine, more: Machine | None, toolkit: Toolkit) -> None:
        self.design, self.more = design, more
        source = board_path(design)
        self.source: Path | None = source
        self.classes = self._classes()
        kit = dataclasses.replace(toolkit, route=Widened(toolkit.route, tuple(self.classes.items())))
        first = Context(machine, "design", asked=gaps_in_file(design), toolkit=kit)
        self.ctx = as_drawn(first, design)
        self.session = Session(design, self.ctx)

    def _classes(self) -> dict[str, float]:
        """Nets that have a net class of their own with wider tracks than the default."""
        if self.source is None or not self.source.is_file():
            return {}
        rules = read_rules(self.source)
        nets = {p.net for p in self.design.board.pads if p.net}
        return {
            n: rules.of(n).width for n in sorted(nets)
            if rules.class_names(n) and rules.of(n).width > rules.default.width
        }  # fmt: skip

    def context(self, change: Change) -> Context:
        if not change.layers or self.more is None:
            return self.ctx
        keep = {k: getattr(self.ctx.machine, k) for k in ("min_gap", "min_track", "edge_clearance")}
        more = self.more.model_copy(
            update={k: max(v or 0, getattr(self.more, k) or 0) for k, v in keep.items()}
        )
        return Context(more, self.ctx.kind, asked=self.ctx.asked, drawn_yards=self.ctx.drawn_yards,
                       toolkit=self.ctx.toolkit)  # fmt: skip

    def tries(self, suspects: list[str]) -> dict[Way, Iterator[Change]]:
        state = self.session.state()
        width, _ = size_of(state.board.outline[0]) if state.board.outline else (0, 0)
        free = [r for r in state.frames if self._may_move(state, r)]
        first = [r for r in dict.fromkeys(suspects) if r in free][:6]
        count = iter(range(1, 10_000))

        def one(way: Way, **more) -> Change:
            return Change(f"t{next(count)}", way, **more)

        def moves() -> Iterator[Change]:
            for turn in (180, 90, 270):
                for ref in first:
                    at = state.frames[ref].turned(state.place(ref), turn)
                    yield one("move", refs=(ref,), to=((ref, at.x, at.y, at.rotation),))
            for step in STEPS:
                for dx, dy in AROUND:
                    for ref in first:
                        at = state.place(ref)
                        to = (ref, round(at.x + dx * step, 4), round(at.y + dy * step, 4), at.rotation)
                        yield one("move", refs=(ref,), to=(to,))

        def swaps() -> Iterator[Change]:
            size = {r: _area(state, r) for r in free}
            pairs = [(abs(size[a] - size[b]) / max(size[a], size[b], 0.01), a, b)
                     for a in first for b in free if a != b and not (b in first and b < a)]  # fmt: skip
            for _, a, b in sorted(pairs)[:12]:
                p, q = state.place(a), state.place(b)
                yield one("swap", refs=(a, b),
                          to=((a, q.x, q.y, p.rotation), (b, p.x, p.y, q.rotation)))  # fmt: skip

        found: dict[Way, Iterator[Change]] = {
            "again": iter([one("again")]), "move": moves(), "swap": swaps(),
        }  # fmt: skip
        if width and len(state.board.outline) >= 1 and self._plain():
            found["larger"] = (
                one("larger", grow=g, grown=sum(g))
                for size in GROW for g in ((size, 0), (0, size), (size, size))
            )  # fmt: skip
        if self.classes:
            found["thinner"] = iter([one("thinner")])
        if self.more:
            found["layer"] = iter([one("layer", layers=self.more.max_layers)])
        return found

    def _plain(self) -> bool:
        loop = self.design.board.outline[0]
        xs, ys = zip(*loop, strict=True)
        return len({round(x, 2) for x in xs}) == 2 and len({round(y, 2) for y in ys}) == 2

    def _may_move(self, state: State, ref: str) -> bool:
        """Nobody says why a hole or a connector at the edge sits where it does, so they stay."""
        if is_hole(state, ref) or not any(p.net for p in state.frames[ref].pads):
            return False
        if not state.board.outline:
            return True
        xs, ys = zip(*state.board.outline[0], strict=True)
        b = state.frames[ref].box_at(state.place(ref))
        inset = min(b[0] - min(xs), b[1] - min(ys), max(xs) - b[2], max(ys) - b[3])
        return ref[:1] not in "JPXH" or inset >= 1.5

    def attempt(self, change: Change) -> tuple[State, list[str], list[str]]:
        """The board with this change, what is wrong with it, and what it gives up."""
        ctx, state = self.context(change), self.session.state()
        nets = {m[0] for m in missing_links(state)} - state.open
        if change.grow != (0, 0):
            xs, ys = zip(*state.board.outline[0], strict=True)
            wide, high = max(xs) - min(xs) + change.grow[0], max(ys) - min(ys) + change.grow[1]
            outline = Outline(shape="rect", width=round(wide, 3), height=round(high, 3), corner=0)
            state = perform(state, Edge(outline=outline, x=min(xs), y=min(ys)), ctx).state
        if change.to:
            at = {
                r: state.place(r).model_copy(update={"x": x, "y": y, "rotation": turn})
                for r, x, y, turn in change.to
            }  # fmt: skip
            state, more = placed(state, at, ctx)
        else:
            state, more = _cleared(state, set(), ctx, set())
        done = _finish(state, nets | more, ctx, "", patience=PATIENCE)
        state = done.state
        if any(z.filled for z in self.design.board.zones):
            state = replace(state, stale=True, kicad=())
        from ..edit.judge import judge

        verdict = judge(state, ctx, self.session.wishes)
        wrong = [f.title for f in verdict.errors if not self.session.is_known(f)]
        wrong += [f"{m[0]} is open" for m in verdict.missing if f"{m[0]} is open" not in wrong]
        thin = self.thinner(state.design)
        if thin and change.way != "thinner":
            wrong.append(thin[0])
        return state, wrong, thin

    def thinner(self, design: Design) -> list[str]:
        old = {id(t) for t in self.design.board.tracks}
        found = []
        for net, width in self.classes.items():
            new = [t.width for t in design.board.tracks if t.net == net and id(t) not in old]
            # A short neck at a small pad is usual and no thinner track.
            slim = [t for t in design.board.tracks if t.net == net and id(t) not in old
                    and t.width < width - 1e-3]  # fmt: skip
            length = sum(abs(t.x1 - t.x2) + abs(t.y1 - t.y2) for t in slim)
            if new and length > 4.0:
                found.append(f"{net} gets {min(new):g} mm instead of the {width:g} mm of its net class")
        return found


def _area(state: State, ref: str) -> float:
    x0, y0, x1, y1 = state.frames[ref].box_at(state.place(ref))
    return (x1 - x0) * (y1 - y0)


def with_state(session: Session, design: Design, ctx: Context) -> Session:
    """The session one step further, as if the user had made this change in the tab Edit."""
    first = session.state()
    frames = {r: f for r, f in first.frames.items() if design.part(r)}
    state = replace(first, design=design, frames=frames).extended(ctx.yard)
    if any(z.filled for z in first.board.zones):
        state = replace(state, stale=True, kicad=())
    refs = [p.ref for p in design.parts if p.ref][:1] or ["-"]
    from ..edit.perform import Done

    session.ctx = ctx
    session._record(Move(refs=refs), first, Done(state, "Changed"), time.perf_counter())
    return session


def kicad_faults(modules, root: Path, session: Session, design: Design, ctx: Context) -> list[str]:
    """What KiCad finds on the copy that the user would get, beyond what it finds on the original."""
    from ..edit.save import _before, _errors, _key, kicad_fill

    engine = SimpleNamespace(modules=modules, root=root)
    session = with_state(session, design, ctx)
    if session.state().stale:
        fill = kicad_fill(engine, session)
        session.before = _before(engine, session) | {_key(f) for f in fill(session.state(0).design)[1]}
        session.refill(fill)
        if not session.verdict.finished:
            return [f.title for f in session.verdict.errors][:3] or ["The copper areas do not hold"]
    before = _before(engine, session)
    with tempfile.TemporaryDirectory(prefix="freppy-why-") as folder:
        _, findings, _ = _write(engine, session, Path(folder) / "made" / "board.kicad_pcb", check=True)
    links = sum(p.value == WIRE_LINK for p in design.parts)
    fresh = [f for f in _errors(findings) if _key(f) not in before]
    gaps = [f for f in fresh if f.rule == "drc_unconnected_items"]
    if links:
        fresh = [f for f in fresh if f not in gaps[:links]]
    return [f.title for f in fresh]


def restored(text: str) -> Design:
    return Design.model_validate(json.loads(text))
