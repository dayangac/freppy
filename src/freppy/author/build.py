from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..checks.names import is_ground, is_power_pin
from ..engine.cache import user_cache
from ..export import ExportError
from ..interfaces import Worker
from ..models import Candidate, Finding, Machine, Severity
from . import prompts
from .caller import STOPPED, Caller
from .circuit import choose_parts, read_spec, write_circuit
from .errors import AuthorStop, finding
from .evaluate import errors_in, judge
from .explore import Pool, Search, default_jobs, explore
from .plan import (
    Plan,
    box,
    check_demands,
    check_ideas,
    check_mouths,
    describe,
    size_problem,
    with_demands,
)
from .schemas import Idea, LayoutReply, Rule
from .score import why_worse
from .toolkit import Toolkit

log = logging.getLogger(__name__)

MAX_SPEC = 8000
FIRST_TRIES = 12


async def build(
    spec: str,
    machine: Machine,
    worker: Worker,
    *,
    candidates: int = 1,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_candidate: Callable[[Candidate], None] | None = None,
    seed: int = 0,
    jobs: int | None = None,
    max_calls: int = 40,
    max_cost_usd: float | None = None,
    tries: int = 3,
    layout_rounds: int = 2,
    stop: Callable[[], bool] = lambda: False,
    toolkit: Toolkit | None = None,
    cache: Path | None = None,
) -> list[Candidate]:
    """Turn a description into boards, best first.

    Every candidate tried comes back: legal ones by score, then the rest, closest first. The list
    is never empty, so check `legal` on the first. Problems, a used up budget included, are
    findings and not exceptions. `on_candidate` gets each full candidate just before its event;
    read it, do not change it. Cancelling the task ends model calls and worker processes.
    `stop` is asked before each model call and each batch, and boards built so far are kept.
    Datasheets and facts are kept in `cache`.
    """
    began = time.monotonic()
    count = 0

    def emit(kind: str, **data) -> None:
        nonlocal count
        if on_event is None:
            return
        count += 1
        try:
            on_event({"type": kind, "seq": count, "t": round(time.monotonic() - began, 3), **data})
        except Exception:
            log.exception("on_event failed for %s", kind)

    def share(candidate: Candidate) -> None:
        if on_candidate is None:
            return
        try:
            on_candidate(candidate)
        except Exception:
            log.exception("on_candidate failed for %s", candidate.id)

    if candidates < 1:
        raise ValueError("candidates must be 1 or more")
    caller = Caller(
        worker, emit, max_calls=max_calls, max_cost_usd=max_cost_usd, tries=tries, stop=stop
    )
    run = _Build(
        spec, machine, caller, toolkit or Toolkit(), emit, candidates, seed,
        default_jobs() if jobs is None else jobs, layout_rounds, stop, share,
        cache or user_cache(),
    )  # fmt: skip
    emit("build_started", machine=machine.name, candidates=candidates, seed=seed)
    try:
        found = await run.go()
    except AuthorStop as e:
        reason = finding(e.rule, e.title, e.detail)
        lost = f"{e.title}: {e.detail}" if e.detail else e.title
        found = [
            Candidate(id="none", findings=[reason, *e.findings], note=e.title, lost_because=lost)
        ]
    except asyncio.CancelledError:
        emit("build_cancelled", usage=caller.usage.model_dump())
        raise
    emit(
        "build_finished",
        legal=sum(c.legal for c in found),
        best=found[0].id if found[0].legal else None,
        score=found[0].score,
        reasons=[] if found[0].legal else [f.title for f in errors_in(found[0].findings)][:5],
        usage=caller.usage.model_dump(),
    )
    return found


class _Build:
    def __init__(
        self, text, machine, caller, toolkit, emit, candidates, seed, jobs, rounds, stop, share, cache
    ) -> None:
        self.text: str = text
        self.machine: Machine = machine
        self.caller: Caller = caller
        self.toolkit: Toolkit = toolkit
        self.emit = emit
        self.candidates: int = candidates
        self.seed: int = seed
        self.jobs: int = jobs
        self.rounds: int = rounds
        self.stop = stop
        self.share = share
        self.cache: Path = cache
        self.placement: list[str] = []
        self.functional: list[str] = []

    async def go(self) -> list[Candidate]:
        if not self.text.strip():
            raise AuthorStop("author.spec", "The description is empty")
        if len(self.text) > MAX_SPEC:
            raise AuthorStop("author.spec", f"The description is over {MAX_SPEC} characters")
        plan, notes = await self._circuit()
        return await self._boards(plan, notes)

    async def _circuit(self) -> tuple[Plan, list[Finding]]:
        self.emit("step_started", step="spec")
        spec = await read_spec(self.caller, self.text, self.machine)
        self.emit("requirements", **spec.model_dump(exclude={"parts"}))
        asked = [
            finding("author.question", q[:160], q, Severity.info, key=str(n))
            for n, q in enumerate(spec.questions)
        ]
        assumed = [
            finding("author.assumption", a[:160], a, Severity.info, key=str(n))
            for n, a in enumerate(spec.assumptions)
        ]
        if spec.impossible:
            raise AuthorStop(
                "author.impossible", "This board cannot be built as described", spec.impossible,
                asked + assumed,
            )  # fmt: skip
        self.placement, self.functional = spec.placement, spec.functional
        assumed += [
            finding("author.assumption", f"Placement: {a}"[:160], a, Severity.info, key=f"place-{n}")
            for n, a in enumerate(spec.functional)
        ]
        plan = Plan(
            title=spec.title,
            parts=[],
            width=spec.width,
            height=spec.height,
            size_fixed=spec.width > 0 and spec.size_is == "exact",
            size_limit=spec.width > 0 and spec.size_is == "at most",
            pours=spec.pours,
        )
        self.emit("step_started", step="parts")
        parts = await choose_parts(self.caller, self.toolkit, self.machine, spec.parts, self.text)
        plan = plan.model_copy(update={"parts": parts})
        self._must_fit(plan, asked + assumed)
        self.emit(
            "parts",
            parts=[
                {"ref": p.ref, "value": p.value, "role": p.role, "footprint": p.source,
                 "pads": len(p.shape.pads), "warnings": p.shape.warnings}
                for p in parts
            ],
        )  # fmt: skip
        self.emit("step_started", step="netlist")
        plan, standing = await write_circuit(
            self.caller, self.toolkit, self.machine, self.text, spec, plan, self.emit,
            cache=self.cache,
        )
        self._must_fit(plan, asked + assumed)
        # Circuit rules run again on every board, so only our own findings are carried along.
        own = [f for f in standing if f.rule.startswith("author.")]
        return plan, [*asked, *assumed, *own, *_doubts(plan), *_unknown_mouths(plan)]

    def _must_fit(self, plan: Plan, notes: list[Finding]) -> None:
        if problem := size_problem(plan, self.machine):
            raise AuthorStop("author.impossible", "The parts do not fit this board", problem, notes)

    async def _ideas(
        self, plan: Plan, trouble: list[str]
    ) -> tuple[list[Idea], list[Finding]]:
        """Layouts to explore, and the placement demands that none of them can promise.

        In replays the baseline scored better than the model's layouts, so the model is asked
        only for the demands and one idea, or for more ideas once a round has failed.
        """
        demands = [*self.placement, *(f"(assumed) {t}" for t in self.functional)]
        if not demands and not trouble:
            return [baseline(plan)], []
        want = 1 if not trouble or self.candidates == 1 else min(4, 2 + self.candidates // 16)
        size = (
            f"The board is {plan.width:g} x {plan.height:g} mm."
            if plan.size_fixed
            else f"The board may be at most {plan.width:g} x {plan.height:g} mm; smaller is better."
            if plan.size_limit
            else "The board size is free: suggest a compact width and height."
        )
        sizes = {
            p.ref: [round(x1 - x0, 1), round(y1 - y0, 1)]
            for p in plan.parts
            for x0, y0, x1, y1 in [box(p)]
        }
        sideways = [p.ref for p in plan.parts if p.mouth and p.mouth.side]
        prompt = prompts.layout(
            self.text, describe(plan), self.machine, size, want, sizes, trouble, demands, sideways
        )

        def check(reply: LayoutReply) -> list[str]:
            asked = [
                Idea(name=f"demand {d.number}", rationale="", rules=d.rules)
                for d in reply.demands
            ]
            return [
                *check_demands(len(demands), reply.demands),
                *check_mouths(sideways, reply),
                *(e for idea in asked for e in check_ideas(plan, [idea], self.machine)),
                *check_ideas(plan, reply.ideas, self.machine),
            ]

        try:
            reply = await self.caller.ask("layout", prompt, LayoutReply, check)
        except AuthorStop as e:
            if e.rule == STOPPED:
                raise
            # The baseline needs no model, so a failed layout call does not end the build.
            self.emit("layout_fallback", reason=str(e))
            return [baseline(plan)], [
                finding(
                    "author.unmet-demand", f"Not applied: {text}"[:200], str(e),
                    Severity.error if n <= len(self.placement) else Severity.warning, key=str(n),
                )
                for n, text in enumerate(demands, 1)
            ]
        ideas = reply.ideas[:want]
        # The first idea gets the first try, and a single board has few of them.
        ideas = [baseline(plan), *ideas]
        unmet = [
            finding(
                "author.unmet-demand",
                f"{'Only partly' if d.rules else 'Not'} ensured: {demands[d.number - 1]}"[:200],
                d.unmet,
                Severity.warning,
                key=str(d.number),
                is_gap=True,
            )
            for d in reply.demands
            if d.unmet
        ]
        return [with_demands(i, reply.demands, len(self.placement)) for i in ideas], unmet

    async def _boards(self, plan: Plan, notes: list[Finding]) -> list[Candidate]:
        trouble: list[str] = []
        attempts: list[Candidate] = []
        unmet: list[Finding] = []
        for n in range(self.rounds):
            if attempts and self.stop():
                break
            self.emit("step_started", step="layout", round=n)
            try:
                ideas, unmet = await self._ideas(plan, trouble)
            except AuthorStop:
                # Only a stop gets here, and it keeps the boards of earlier rounds.
                if not attempts:
                    raise
                break
            self.emit("ideas", ideas=[i.model_dump() for i in ideas])
            search = Search(plan, ideas, self.machine, self.seed + n, "c" if not n else f"r{n}c")
            pool = Pool(plan, ideas, self.machine, self.toolkit, self.jobs)
            single = self.candidates == 1
            total = FIRST_TRIES if single else self.candidates
            self.emit("step_started", step="search", round=n, count=total)
            try:
                why = await explore(
                    search, pool, total, self.emit,
                    first_legal=single, stop=self.stop, share=self.share,
                )
            finally:
                pool.close()
            ranked = search.ranked()
            legal = [c for c in ranked if c.legal]
            self.emit("search_finished", reason=why, tried=len(ranked), legal=len(legal))
            attempts += ranked
            if legal:
                break
            if not attempts:
                raise AuthorStop(STOPPED, "Stopped before any candidate was built")
            if why == "stopped":
                break
            if why == "crashed":
                # A new layout cannot mend a broken module, so spend nothing more.
                break
            trouble = failures(ranked)
            self.emit("repair", round=n + 1, failures=trouble)
        notes = notes + unmet
        if not errors_in(notes):
            await self._fill(plan, attempts)
        return self._finish(plan, sorted(attempts, key=_order), notes)

    async def _fill(self, plan: Plan, found: list[Candidate]) -> None:
        """Fill the copper areas of the best board and check it again, until one passes."""
        for c in sorted((c for c in found if c.legal), key=_order):
            if not any(z.net for z in c.design.board.zones):
                return
            try:
                design = await asyncio.to_thread(self.toolkit.fill, c.design, self.machine)
            except ExportError as e:
                c.findings.append(
                    finding(
                        "author.unfilled", "The copper areas were not filled, so not checked",
                        str(e), Severity.info, is_gap=True,
                    )
                )  # fmt: skip
                return
            faults = errors_in(judge(plan, design, self.machine, self.toolkit))
            if not faults:
                c.design = design
                return
            c.legal, c.score, c.step = False, None, "check"
            c.findings += faults
            c.lost_because = f"Failed a check once its copper areas were filled: {faults[0].title}"

    def _finish(
        self, plan: Plan, found: list[Candidate], notes: list[Finding]
    ) -> list[Candidate]:
        """Attach what is known about the circuit; an unsettled fault makes every board illegal."""
        for c in found:
            c.findings = [*c.findings, *(f.model_copy() for f in notes)]
            if errors_in(notes):
                c.legal, c.score, c.step = False, None, "check"
                c.lost_because = f"The board does not meet the description: {errors_in(notes)[0].title}"
        best = found[0] if found[0].legal else None
        for c in found[1:]:
            if c.legal:
                c.lost_because = why_worse(plan, c.metrics, best.metrics)
        self.emit(
            "ranking",
            best=best.id if best else None,
            candidates=[
                {"id": c.id, "legal": c.legal, "score": c.score, "lost_because": c.lost_because}
                for c in found
            ],
        )
        return found


def _doubts(plan: Plan) -> list[Finding]:
    return [
        finding(
            "author.assumed-size", f"Check the size of {p.ref} before buying it",
            f"Footprint {p.source}: {p.doubt}. The assumption was wrong or the part differs.",
            Severity.warning, p.ref, locations=[{"ref": p.ref}],
        )
        for p in plan.parts if p.doubt
    ]  # fmt: skip


def _unknown_mouths(plan: Plan) -> list[Finding]:
    lost = [p for p in plan.parts if p.ref[0] == "J" and p.mouth is None]
    return [
        finding(
            "author.connector-direction",
            f"Check which way {p.ref} opens",
            f"Footprint {p.source} does not show its mating side, so nothing made it face the "
            "board edge.",
            Severity.warning, p.ref, locations=[{"ref": p.ref}],
        )
        for p in lost
    ]  # fmt: skip


def _order(c: Candidate) -> tuple:
    return (
        not c.legal,
        -(c.score or 0),
        c.design is None,
        c.metrics.get("unrouted", 1e6),
        len(errors_in(c.findings)),
        c.metrics.get("placement_off_mm", 0),
        c.id,
    )


def failures(ranked: list[Candidate]) -> list[str]:
    """The most common reasons in a failed search, for the next layout prompt."""
    counts = Counter(
        text for c in ranked for text in {f"{f.title}. {f.detail}"[:200] for f in errors_in(c.findings)}
    )
    return [f"{n} of {len(ranked)}: {text}" for text, n in counts.most_common(12)]


def baseline(plan: Plan) -> Idea:
    """A plain layout from the netlist alone: capacitors by supply pins, connectors at the edges."""
    owner = plan.net_of()
    rules = []
    supply = [
        (p.ref, n) for p in plan.parts for n in p.numbers
        if p.ref.startswith("U") and not is_ground(owner.get((p.ref, n)))
        and (p.pin_types.get(n) in ("power_in", "power_out") or is_power_pin(p.pin_name(n)))
    ]  # fmt: skip
    used: Counter = Counter()
    for part in plan.parts:
        if not (part.ref[0] == "C" and part.ref[1:].isdigit()):
            continue
        for number in part.numbers:
            net = owner.get((part.ref, number))
            pins = [s for s in supply if owner.get(s) == net and not is_ground(net)]
            if pins:
                ref, pin = min(pins, key=lambda s: (used[s], s))
                used[ref, pin] += 1
                items = [f"{part.ref}.{number}", f"{ref}.{pin}"]
                rules.append(Rule(kind="near", items=items, distance=used[ref, pin]))
                break
    edges = ("left", "right", "bottom", "top")
    connectors = [p.ref for p in plan.parts if p.ref[0] == "J"]
    rules += [
        Rule(kind="edge", items=[ref], edge=edges[n % 4], distance=1)
        for n, ref in enumerate(connectors)
    ]
    return Idea(name="baseline", rationale="Made from the netlist without a model.", rules=rules)
