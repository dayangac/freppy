from __future__ import annotations

import asyncio
import dataclasses
import math
import random
from collections.abc import Iterator
from dataclasses import dataclass, field

from ...author.ampacity import heavy_pins, net_amps, widths_for
from ...author.build import _Build, baseline
from ...author.copper import WIRE_LINK
from ...author.edge import loop_of, size_of, with_edge
from ...author.evaluate import Job, errors_in, evaluate
from ...author.plan import Plan, PlanPart, box, size_problem
from ...author.saved import SavedPlan
from ...author.schemas import Idea, Rule
from ...author.toolkit import Toolkit, Variant
from ...models import Candidate, Design, Machine, Outline, Placement
from .model import Way

STEPS = (1.0, 2.0, 4.0)
AROUND = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1))
GROW = (2, 4, 6, 10, 15, 20, 30, 45)
# Growth in mm of both sides, for a first answer.
LEAPS = (4, 10, 20, 45)
# One board may take this many seconds to route, so that a slow one does not use up all the time.
ROUTE_SECONDS = 15


@dataclass(frozen=True)
class Capped:
    """The router with less time than a build gives it."""

    inner: object
    seconds: float

    def __call__(self, design, machine, **options):
        return self.inner(design, machine, **options | {"timeout": min(self.seconds, options.get("timeout", 60))})


@dataclass(frozen=True)
class Try:
    """One change, ready to be judged in any process."""

    id: str
    way: Way
    plan: Plan
    idea: Idea
    machine: Machine
    variant: Variant
    grown: float = 0
    refs: tuple[str, ...] = ()
    outline: Outline | None = None
    layers: int | None = None
    gives_up: tuple[str, ...] = ()


@dataclass
class Tested:
    candidate: Candidate
    problems: list[str] = field(default_factory=list)


def centre(part: PlanPart, at: Placement) -> tuple[float, float]:
    """The middle of the body, which is what the solver places."""
    x0, y0, x1, y1 = box(part)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    cy = -cy if at.side == "bottom" else cy
    a = math.radians(at.rotation)
    return at.x + cx * math.cos(a) + cy * math.sin(a), at.y + cy * math.cos(a) - cx * math.sin(a)


class Bench:
    """The changes that can be tried on one failed layout of a build."""

    def __init__(
        self, saved: SavedPlan, note: str, design: Design | None, machine: Machine,
        more: Machine | None, suspects: list[str], placed: bool,
    ) -> None:  # fmt: skip
        self.saved, self.plan, self.machine, self.more = saved, saved.plan, machine, more
        self.ideas = saved.ideas or [baseline(self.plan)]
        self.idea = next((i for i in self.ideas if note.startswith(i.name)), self.ideas[0])
        self.design, self.placed = design, placed and design is not None
        self.count = 0
        self.rng = random.Random("freppy/why")
        held = {i for r in self.idea.rules if r.kind == "fixed" for i in r.items}
        every = [p.ref for p in self.plan.parts if p.ref not in held]
        first = [r for r in dict.fromkeys(suspects) if r in every]
        self.free = first + sorted((r for r in every if r not in first), key=self._area)
        self.suspects = first or self.free[:4]
        self.held = [r for r in dict.fromkeys(suspects) if r in held][:4]
        self.now = self._exact()
        if self.placed:
            left, top = (min(p[k] for p in design.board.outline[0]) for k in (0, 1))
            self.at = {}
            for part in self.plan.parts:
                pose = design.part(part.ref).placement
                x, y = centre(part, pose)
                self.at[part.ref] = (x - left, y - top, pose.rotation)
            self.back = [p.ref for p in design.parts if p.placement and p.placement.side == "bottom"]

    def _area(self, ref: str) -> float:
        x0, y0, x1, y1 = box(self.plan.part(ref))
        return (x1 - x0) * (y1 - y0)

    def _exact(self) -> Outline:
        """The board edge as a shape that is kept, also where it hugged the parts."""
        want = self.plan.outline
        if want.shape != "fit":
            return want
        if self.placed:
            width, height = size_of(self.design.board.outline[0])
        else:
            width, height = self.plan.width, self.plan.height
        if not width or not height:
            side = 1.6 * math.sqrt(sum(self._area(p.ref) for p in self.plan.parts))
            width = height = side
        return Outline(shape="rect", width=round(width, 3), height=round(height, 3),
                       corner=min(want.corner, width / 4, height / 4))  # fmt: skip

    def _try(self, way: Way, idea: Idea, outline: Outline, *, machine: Machine | None = None, **more) -> Try:
        self.count += 1
        plan = with_edge(self.plan, outline)
        turns, back = more.pop("turns", {}), more.pop("back", [])
        variant = Variant(
            seed=self.rng.randrange(2**31), slack=more.pop("slack", 2.5), spacing=more.pop("spacing", 0.1),
            width=plan.width, height=plan.height, rotations=turns, bottom=back,
        )  # fmt: skip
        return Try(f"t{self.count}", way, plan, idea, machine or self.machine, variant,
                   outline=outline if way == "larger" else None, **more)  # fmt: skip

    def pinned(self, way: Way, to: dict[str, tuple], *, outline=None, machine=None, loose=(), **more) -> Try:
        """The layout as it is, but for the parts in `to` and those in `loose`."""
        at = self.at | to
        rules = [r for r in self.idea.rules if r.kind != "fixed"]
        rules += [
            Rule.model_construct(kind="fixed", items=[r], edge="", distance=0, x=x, y=y, must=True)
            for r, (x, y, _) in at.items() if r not in loose
        ]  # fmt: skip
        idea = Idea.model_construct(name=self.idea.name, rationale="", rules=rules, width=0, height=0)
        turns = {r: turn for r, (_, _, turn) in at.items() if r not in loose}
        two = (machine or self.machine).max_layers > 1
        return self._try(way, idea, outline or self.now, machine=machine, turns=turns,
                         back=self.back if two else [], **more)  # fmt: skip

    def anew(self, way: Way, n: int, *, outline=None, machine=None, **more) -> Try:
        """All parts placed again."""
        idea = self.ideas[n % len(self.ideas)]
        return self._try(way, idea, outline or self.now, machine=machine,
                         slack=(1.0, 1.6, 2.5)[n % 3], spacing=(0.25, 0.1, 0.6, 0.4)[n % 4], **more)  # fmt: skip

    def tries(self) -> dict[Way, Iterator[Try]]:
        """What to try, by kind, each kind with its cheapest first."""
        found: dict[Way, Iterator[Try]] = {}
        fits = not size_problem(with_edge(self.plan, self.now), self.machine)
        if self.placed:
            found["again"] = iter([self.pinned("again", {}) for _ in range(3)])
            found["move"] = self._moves()
            found["swap"] = self._swaps()
        if fits:
            found["arrange"] = (self.anew("arrange", n) for n in range(24))
        found["larger"] = self._larger()
        if self.more:
            found["layer"] = self._layers()
        return found

    def _moves(self) -> Iterator[Try]:
        some = self.suspects[:6]
        for turn in (180, 90, 270):
            for ref in some:
                x, y, now = self.at[ref]
                yield self.pinned("move", {ref: (x, y, (now + turn) % 360)}, refs=(ref,))
        for ref in some:
            yield self.pinned("move", {}, loose=(ref,), refs=(ref,))
        width, height = size_of(loop_of(self.now))
        for step in STEPS:
            for dx, dy in AROUND:
                for ref in some:
                    x, y, turn = self.at[ref]
                    to = x + dx * step, y + dy * step, turn
                    if 0 < to[0] < width and 0 < to[1] < height:
                        yield self.pinned("move", {ref: to}, refs=(ref,))

        for step in STEPS:
            for dx, dy in AROUND:
                for ref in self.held:
                    x, y, turn = self.at[ref]
                    to = x + dx * step, y + dy * step, turn
                    if 0 < to[0] < width and 0 < to[1] < height:
                        yield self._unheld(self.pinned("move", {ref: to}, refs=(ref,)), ref)

    def _unheld(self, one: Try, ref: str) -> Try:
        """The same change without the wish that this part stays where it is, and that is said."""
        wishes = [
            w.model_copy(update={"rules": [r for r in w.rules if r.kind != "fixed" or ref not in r.items]})
            for w in one.plan.wishes
        ]  # fmt: skip
        x, y, _ = self.at[ref]
        return dataclasses.replace(
            one, plan=one.plan.model_copy(update={"wishes": wishes}),
            gives_up=(f"{ref} was to stay at {x:.4g}, {y:.4g} mm",),
        )  # fmt: skip

    def _swaps(self) -> Iterator[Try]:
        pairs = [
            (abs(self._area(a) - self._area(b)) / max(self._area(a), self._area(b)), a, b)
            for a in self.suspects[:6] for b in self.free if a != b and not (b in self.suspects and b < a)
        ]  # fmt: skip
        for _, a, b in sorted(pairs)[:12]:
            (ax, ay, at), (bx, by, bt) = self.at[a], self.at[b]
            yield self.pinned("swap", {a: (bx, by, at), b: (ax, ay, bt)}, refs=(a, b))

    def grown(self, wide: float, high: float) -> Outline:
        now = self.now
        if now.shape == "rect":
            return now.model_copy(update={"width": round(now.width + wide, 3), "height": round(now.height + high, 3)})
        if now.shape == "circle":
            return now.model_copy(update={"width": round(now.width + max(wide, high), 3)})
        w, h = size_of(now.points)
        return now.model_copy(update={
            "points": [(round(x * (w + wide) / w, 3), round(y * (h + high) / h, 3)) for x, y in now.points]
        })  # fmt: skip

    def _larger(self) -> Iterator[Try]:
        # A few wide steps first, so that a cramped board gets an answer; then the small ones.
        for n, size in enumerate(LEAPS, 1):
            yield from self._sized(size, size, n)
        for n in range(3):
            for size in GROW:
                if self.now.shape != "circle":
                    yield from self._sized(size, 0, n)
                    yield from self._sized(0, size, n)
                yield from self._sized(size, size, n)

    def _sized(self, wide: float, high: float, n: int = 0) -> Iterator[Try]:
        outline = self.grown(wide, high)
        if size_problem(with_edge(self.plan, outline), self.machine):
            return
        more = {"outline": outline, "grown": wide + high}
        if self.placed and n == 0:
            yield self.pinned("larger", {}, **more)
        yield self.anew("larger", n, **more)

    def _layers(self) -> Iterator[Try]:
        more = {"machine": self.more, "layers": self.more.max_layers}
        if size_problem(with_edge(self.plan, self.now), self.more):
            return
        for n in range(6):
            if self.placed and n < 2 and self.more.max_layers == 2:
                yield self.pinned("layer", {}, **more)
            yield self.anew("layer", n, **more)


def attempt(one: Try, toolkit: Toolkit) -> Tested:
    """The board with this change, judged like any board of a build."""
    quick = dataclasses.replace(toolkit, route=Capped(toolkit.route, ROUTE_SECONDS))
    made = evaluate(one.plan, [one.idea], one.machine, quick, Job(id=one.id, variant=one.variant))
    if made.legal:
        run = _Build("", one.machine, toolkit, None, None, 1, 0, 0, 1, None, None, None, None, None)
        asyncio.run(run._fill(one.plan, [made]))
    return Tested(made, [] if made.legal else [made.lost_because])


def links(design: Design) -> int:
    return sum(p.value == WIRE_LINK for p in design.parts)


def thinner(plan: Plan, design: Design, machine: Machine) -> list[str]:
    """Nets whose current was assumed and whose track became thinner than that asks for."""
    stated, found = net_amps(plan), []
    for net, width in widths_for(plan, machine).items():
        own = [t.width for t in design.board.tracks if t.net == net]
        if net not in stated and own and max(own) < width - 1e-3 and len({r for r, _ in heavy_pins(plan, net)}) > 1:
            found.append(f"{net} gets {max(own):g} mm instead of {width:g} mm for its assumed current")
    return found


def _middle(design: Design, ref: str) -> tuple[float, float] | None:
    pads = [p for p in design.board.pads if p.ref == ref] if design.board else []
    return (sum(p.x for p in pads) / len(pads), sum(p.y for p in pads) / len(pads)) if pads else None


def moved(old: Design, new: Design) -> dict[str, tuple[float, float, float]]:
    """How far the middle of each part went, and how it was turned."""
    found = {}
    for part in old.parts:
        other = new.part(part.ref)
        if not part.placement or not other or not other.placement or part.value == WIRE_LINK:
            continue
        a, b = part.placement, other.placement
        p, q = _middle(old, part.ref) or (a.x, a.y), _middle(new, part.ref) or (b.x, b.y)
        step = round(q[0] - p[0], 2), round(q[1] - p[1], 2), round((b.rotation - a.rotation) % 360, 1)
        if any(abs(s) > 0.02 for s in step) or a.side != b.side:
            found[part.ref] = step
    return found


__all__ = ["Bench", "Tested", "Try", "attempt", "errors_in", "links", "moved", "thinner"]
