from __future__ import annotations

import math
import random
import time
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from ...author.plan import Plan, PlanPart
from ...author.score import measure, score
from ...checks.names import is_ground
from ...models import Finding, PartShape, Placement
from .context import Context
from .frames import _out
from .judge import Verdict, judge
from .ops import Arrange, Pose
from .perform import Done, Refused, areas_of, is_hole, perform
from .rules import Wish, broken, excess
from .state import State
from .wiring import stitches

# How far one small move may go, in mm; each strength gives one proposal.
STRENGTHS = (0.6, 1.5, 3.0, 0.0)
ROOM = 0.2
# What a millimetre too close costs, in millimetres of track.
PUSH = 50.0
SEARCH_SECONDS = 0.8
MOST_SECONDS = 8.0
ROUNDS = 3


@dataclass
class Proposal:
    op: Arrange
    done: Done
    verdict: Verdict
    score: float
    metrics: dict[str, float]


def plan_for(state: State, ctx: Context) -> Plan:
    """The plan of the board, or for a board without one just enough of it to give a score."""
    if ctx.plan:
        return ctx.plan
    parts = [
        PlanPart(ref=r, value=r, source="", shape=PartShape(name=r, source="", pads=f.local,
                                                            courtyard=f.courtyard))
        for r, f in state.frames.items() if f.local
    ]  # fmt: skip
    nets = {n.name: [(x.ref, x.pin) for x in n.nodes] for n in state.design.nets}
    return Plan(title=state.design.name, parts=parts, nets=nets)


def rated(state: State, ctx: Context) -> tuple[float, dict[str, float]]:
    plan = plan_for(state, ctx)
    # A build is scored before its areas are laid, so vias that only join areas do not count.
    lone = stitches(state.design, {z.net for z in state.board.zones if z.net})
    bare = state.with_board(vias=[v for i, v in enumerate(state.board.vias) if i not in lone])
    metrics = measure(plan, bare.design, ctx.machine, ctx.toolkit)
    return score(plan, metrics), metrics


def _tree(points: list[tuple[float, float]]) -> float:
    """Length of the shortest tree over a few points."""
    if len(points) < 2:
        return 0.0
    left = {p: math.dist(points[0], p) for p in points[1:]}
    total = 0.0
    while left:
        near = min(left, key=left.get)
        total += left.pop(near)
        left = {p: min(d, math.dist(near, p)) for p, d in left.items()}
    return total


class Search:
    """Small moves of the parts that are free, judged by the length of the open links."""

    def __init__(
        self, state: State, ctx: Context, wishes: list[Wish], seed: int, errors: list[Finding] = ()
    ) -> None:
        self.state, self.wishes, self.rng = state, wishes, random.Random(seed)
        self.now = {r: state.place(r) for r in state.frames}
        self.pads = {
            r: [(p.x, p.y, p.net) for p in f.local if p.net] for r, f in state.frames.items()
        }
        self.nets: dict[str, set[str]] = defaultdict(set)
        for ref, pads in self.pads.items():
            for *_, net in pads:
                self.nets[net].add(ref)
        covered = {z.net for z in state.board.zones if z.net}
        self.weight = {n: 0.2 if n in covered or is_ground(n) else 1.0 for n in self.nets}
        self.both = {r for r, f in state.frames.items() if any(p.drill for p in f.pads)}
        self.boxes = {r: f.box_at(self.now[r]) for r, f in state.frames.items()}
        xs, ys = zip(*state.board.outline[0], strict=True)
        self.edge = min(xs), min(ys), max(xs), max(ys)
        # Parts may stay as near as they are, unless that is what is wrong.
        wrong = [{s.ref for s in f.locations if s.ref} for f in errors]
        pairs = {(a, b) for refs in wrong for a in refs for b in refs if a < b}
        alone = {ref for f in errors if f.rule == "machine.edge" for s in f.locations if (ref := s.ref)}
        self.room = {
            r: ROOM + ctx.edge if r in alone else min(ROOM + ctx.edge, self._inset(r))
            for r in self.boxes
        }
        self.apart = {
            (a, b): ROOM if (a, b) in pairs else min(ROOM, self._gap(a, b))
            for a in self.boxes for b in self.boxes if a < b
        }  # fmt: skip
        self.free = [r for r in state.frames if r not in state.locked and self._may_move(r, ctx, wrong)]
        self.faults = {f.id for f in broken(state, wishes)}
        # Rules that are broken pull their parts back.
        self.pulls = [w for n, w in enumerate(wishes) if f"edit.rule-{n}" in self.faults]
        self.lengths = {n: self._length(n) for n in self.nets}

    def _may_move(self, ref: str, ctx: Context, wrong: list[set[str]]) -> bool:
        if is_hole(self.state, ref) or not self.pads[ref]:
            return False
        # Without a plan nobody says that a connector belongs to the edge it sits at.
        return ctx.plan is not None or self._inset(ref) >= 1.0 or any(ref in w for w in wrong)

    def _inset(self, ref: str) -> float:
        a, e = self.boxes[ref], self.edge
        return min(a[0] - e[0], a[1] - e[1], e[2] - a[2], e[3] - a[3])

    def _gap(self, a: str, b: str) -> float:
        p, q = self.boxes[a], self.boxes[b]
        return max(p[0] - q[2], q[0] - p[2], p[1] - q[3], q[1] - p[3])

    def _length(self, net: str) -> float:
        points = [
            _out(self.now[r], x, y) for r in self.nets[net] for x, y, n in self.pads[r] if n == net
        ]
        return self.weight[net] * _tree(list(dict.fromkeys(points)))

    def _crowding(self, refs: Collection[str]) -> float:
        """How many millimetres these parts lack to others and to the edge."""
        lack = 0.0
        for a in refs:
            lack += max(0.0, self.room[a] - self._inset(a))
            for b in self.boxes:
                if a == b or (b in refs and b < a):
                    continue
                near = self.now[a].side == self.now[b].side or a in self.both or b in self.both
                if near:
                    lack += max(0.0, self.apart[min(a, b), max(a, b)] - self._gap(a, b))
        return lack

    def _keeps_rules(self) -> bool:
        if not self.wishes:
            return True
        return {f.id for f in broken(self._trial(), self.wishes)} <= self.faults

    def _trial(self) -> State:
        return self.state.moved({r: at for r, at in self.now.items() if at != self.state.place(r)})

    def _pull(self, refs: Collection[str]) -> float:
        own = [w for w in self.pulls if any(r in refs for r in w.refs)]
        return excess(self._trial(), own) if own else 0.0

    def _step(self, reach: float) -> dict[str, Placement]:
        ref = self.rng.choice(self.free)
        at, frame = self.now[ref], self.state.frames[ref]
        kind = self.rng.random()
        if kind < 0.15:
            return {ref: frame.turned(at, self.rng.choice((90, 180, 270)))}
        if kind < 0.25 and len(self.free) > 1:
            other = self.rng.choice([r for r in self.free if r != ref])
            to = self.now[other]
            return {ref: at.model_copy(update={"x": to.x, "y": to.y}),
                    other: to.model_copy(update={"x": at.x, "y": at.y})}  # fmt: skip
        dx, dy = (round(self.rng.gauss(0, reach) / 0.05) * 0.05 for _ in "xy")
        return {ref: at.model_copy(update={"x": round(at.x + dx, 6), "y": round(at.y + dy, 6)})}

    def run(self, reach: float, seconds: float, most: int = 6000) -> dict[str, Placement]:
        """New places for the parts that moved."""
        if not self.free:
            return {}
        end = time.monotonic() + seconds
        for _ in range(most):
            if time.monotonic() > end:
                break
            new = {r: at for r, at in self._step(reach).items() if at != self.now[r]}
            old = {r: (self.now[r], self.boxes[r]) for r in new}
            crowded = self._crowding(new.keys()) + self._pull(new.keys())
            for r, at in new.items():
                self.now[r], self.boxes[r] = at, self.state.frames[r].box_at(at)
            nets = {n for r in new for *_, n in self.pads[r]}
            eased = crowded - self._crowding(new.keys()) - self._pull(new.keys())
            fresh = {n: self._length(n) for n in nets} if eased > -1e-6 else {}
            gain = PUSH * eased + sum(self.lengths[n] - length for n, length in fresh.items())
            if gain > 0.01 and self._keeps_rules():
                self.lengths |= fresh
                continue
            for r, (at, box) in old.items():
                self.now[r], self.boxes[r] = at, box
        return {r: at for r, at in self.now.items() if at != self.state.place(r)}


def _worth(verdict: Verdict, points: float) -> tuple:
    return -len(verdict.missing), -len(verdict.errors), points


def tidy(state: State, ctx: Context, wishes: list[Wish], seconds: float = MOST_SECONDS) -> Proposal | None:
    """The best board near this one, or None if nothing better was found."""
    if not any(True for r in state.frames if r not in state.locked):
        raise Refused("Every part is locked")
    began = time.monotonic()
    first = judge(state, ctx, wishes)
    before = _worth(first, rated(state, ctx)[0])
    best: Proposal | None = None
    seed = 0
    for _ in range(ROUNDS):
        start, gained = best.done.state if best else state, False
        errors = best.verdict.errors if best else first.errors
        for reach in STRENGTHS:
            if time.monotonic() - began > seconds:
                return best
            seed += 1
            found = _proposal(state, start, ctx, wishes, errors, reach, seed)
            if areas_of(state) - areas_of(found.done.state):
                continue
            worth = _worth(found.verdict, found.score)
            line = _worth(best.verdict, best.score) if best else before
            if worth[:2] > line[:2] or worth[:2] == line[:2] and worth[2] >= line[2] + 0.05:
                best, gained = found, True
        if not gained:
            break
    return best


def _proposal(
    state: State, start: State, ctx: Context, wishes: list[Wish], errors: list[Finding],
    reach: float, seed: int,
) -> Proposal:
    search = Search(start, ctx, wishes, seed, errors)
    if not search.free:
        raise Refused("No part is free to move")
    if reach:
        search.run(reach, SEARCH_SECONDS)
    # Even parts that stay get new tracks: that alone often shortens a board edited by hand.
    op = Arrange(poses={r: Pose(**search.now[r].model_dump()) for r in search.free},
                 note="Cleaned up", fresh=True)  # fmt: skip
    done = perform(state, op, ctx)
    points, metrics = rated(done.state, ctx)
    return Proposal(op, done, judge(done.state, ctx, wishes), points, metrics)
