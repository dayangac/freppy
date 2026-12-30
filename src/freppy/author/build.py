from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from ..checks.names import is_ground, is_power_pin
from ..checks.spacing import net_gaps
from ..engine.cache import user_cache
from ..export import ExportError
from ..interfaces import Worker
from ..models import Candidate, Finding, Machine, Outline, Severity, Usage
from . import prompts
from .ampacity import thin_copper, widths_for
from .assumed import corrections
from .blocks import Blocks, with_rules
from .caller import STOPPED, Caller
from .circuit import check_refs, choose_parts, read_spec, write_circuit
from .copper import planes_of
from .edge import edge_conflict, outline_problem, size_of, stated_edge, told, with_edge
from .errors import AuthorStop, finding
from .evaluate import errors_in, judge
from .explore import Pool, Search, check_workers, default_jobs, explore
from .gaps import VOLTAGE_RULES, voltage_findings
from .pinnames import listed
from .plan import (
    Plan,
    PlanPart,
    Wish,
    box,
    check_demands,
    check_ideas,
    check_mouths,
    describe,
    load_contacts,
    size_problem,
    with_demands,
)
from .saved import SavedPlan, read_plan
from .schemas import Approved, ApprovedWithBlocks, Idea, LayoutReply, Rule, SpecReply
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
    outline: Outline | None = None,
    layers: int | None = None,
    on_plan: Callable[[dict[str, Any]], None] | None = None,
    blocks: Blocks | None = None,
    approved: dict[str, Any] | None = None,
) -> list[Candidate]:
    """Turn a description into boards, best first.

    Every candidate tried comes back: legal ones by score, then the rest, closest first. The list
    is never empty, so check `legal` on the first. Problems, a used up budget included, are
    findings and not exceptions. `on_candidate` gets each full candidate just before its event;
    read it, do not change it. Cancelling the task ends model calls and worker processes.
    `stop` is asked before each model call and each batch, and boards built so far are kept.
    Datasheets and facts are kept in `cache`.

    `outline` and `layers` win over the description. `on_plan` gets the JSON for `relayout` as soon
    as the circuit and its layout ideas stand, and again if new ideas are made. `blocks` offers
    ready circuits to the model; without it nothing about them is said.

    `approved` holds the first step as the user approved it, so the model is not asked for it:
    `spec` is a SpecReply, and `supplies` lists `{name, refs, volts, amps}` that the copper must
    carry at least. Raises ValueError if it is not valid.
    """
    run = _Build(
        spec, machine, toolkit or Toolkit(), on_event, on_candidate, candidates, seed, jobs,
        layout_rounds, stop, cache, outline, layers, on_plan, blocks,
    )  # fmt: skip
    if approved is not None:
        kind = Approved
        if blocks and isinstance(first := approved.get("spec"), dict):
            kind, approved = ApprovedWithBlocks, approved | {"spec": {"blocks": []} | first}
        run.approved = kind.model_validate(approved)
    run.caller = Caller(
        worker, run.emit, max_calls=max_calls, max_cost_usd=max_cost_usd, tries=tries, stop=stop
    )
    return await run.report(run.go())


async def relayout(
    plan: dict[str, Any],
    machine: Machine,
    *,
    outline: Outline | None = None,
    layers: int | None = None,
    candidates: int = 1,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_candidate: Callable[[Candidate], None] | None = None,
    seed: int = 0,
    jobs: int | None = None,
    stop: Callable[[], bool] = lambda: False,
    toolkit: Toolkit | None = None,
    on_plan: Callable[[dict[str, Any]], None] | None = None,
) -> list[Candidate]:
    """Place and route a circuit from `on_plan` again, without a model.

    What is left out stays as it was. The events and the result are those of `build`, from the
    `layout` step on. Raises ValueError if `plan` is not a plan that `on_plan` could have given.
    """
    saved = read_plan(plan, machine)
    run = _Build(
        "", machine, toolkit or Toolkit(), on_event, on_candidate, candidates, seed, jobs, 1, stop,
        None, outline or saved.outline, layers or saved.layers, on_plan,
    )  # fmt: skip
    return await run.report(run.again(saved))


class _Build:
    def __init__(
        self, text, machine, toolkit, on_event, on_candidate, candidates, seed, jobs, rounds, stop,
        cache, outline, layers, on_plan, blocks=None,
    ) -> None:  # fmt: skip
        if candidates < 1:
            raise ValueError("candidates must be 1 or more")
        self.text: str = text
        self.machine: Machine = machine
        self.asked: Machine = machine
        self.caller: Caller | None = None
        self.toolkit: Toolkit = toolkit
        self.on_event, self.on_candidate, self.on_plan = on_event, on_candidate, on_plan
        self.blocks: Blocks | None = blocks
        self.candidates: int = candidates
        self.seed: int = seed
        self.jobs: int = default_jobs() if jobs is None else jobs
        self.rounds: int = rounds
        self.stop = stop
        self.cache: Path = cache or user_cache()
        self.outline: Outline | None = outline
        self.layers: int | None = layers
        self.placement: list[str] = []
        self.functional: list[str] = []
        self.wishes: list[Wish] = []
        self.approved: Approved | None = None
        self.began, self.count = time.monotonic(), 0

    def emit(self, kind: str, **data) -> None:
        if self.on_event is None:
            return
        self.count += 1
        t = round(time.monotonic() - self.began, 3)
        try:
            self.on_event({"type": kind, "seq": self.count, "t": t, **data})
        except Exception:
            log.exception("on_event failed for %s", kind)

    def share(self, candidate: Candidate) -> None:
        if self.on_candidate is None:
            return
        try:
            self.on_candidate(candidate)
        except Exception:
            log.exception("on_candidate failed for %s", candidate.id)

    @property
    def usage(self) -> dict[str, Any]:
        return (self.caller.usage if self.caller else Usage()).model_dump()

    async def report(self, work: Coroutine[Any, Any, list[Candidate]]) -> list[Candidate]:
        """Run the build with its first and last event, and turn a stop into a finding."""
        self.emit(
            "build_started", machine=self.machine.name, candidates=self.candidates, seed=self.seed
        )
        try:
            found = await work
        except AuthorStop as e:
            reason = finding(e.rule, e.title, e.detail)
            lost = f"{e.title}: {e.detail}" if e.detail else e.title
            found = [
                Candidate(
                    id="none", findings=[reason, *e.findings], note=e.title, lost_because=lost
                )
            ]
        except asyncio.CancelledError:
            self.emit("build_cancelled", usage=self.usage)
            raise
        self.emit(
            "build_finished",
            legal=sum(c.legal for c in found),
            best=found[0].id if found[0].legal else None,
            score=found[0].score,
            reasons=[]
            if found[0].legal
            else [f.title for f in errors_in(found[0].findings)][:5],
            usage=self.usage,
        )
        return found

    def _settle(self, plan: Plan, said: int = 0, stated: Outline | None = None) -> Plan:
        """Fix the edge and the layer count, and say on what they rest."""
        self.conflicts: list[Finding] = []
        chosen = self.outline or stated or Outline()
        if problem := outline_problem(chosen):
            raise AuthorStop("author.impossible", "This board edge cannot be made", problem)
        if self.outline and (against := edge_conflict(chosen, stated, plan.limit)):
            self._conflict("edge", f"The board edge is {told(chosen)} as chosen", against)
        most = self.machine.max_layers
        layers = self.layers or said or min(2, most)
        if self.layers and said and said != self.layers:
            self._conflict("layers", f"The board has {_layers(layers)} as chosen", _layers(said))
        self.machine = _chosen(self.toolkit, self.machine, layers)
        plan = with_edge(plan, chosen)
        self.emit(
            "board", outline=chosen.model_dump(), layers=layers, machine=self.machine.name,
            width=plan.width, height=plan.height, size_limit=plan.size_limit,
        )  # fmt: skip
        return plan

    def _conflict(self, key: str, chosen: str, stated: str) -> None:
        text = f"{chosen}; the description says {stated}."
        self.conflicts.append(
            finding("author.assumption", text[:160], text, Severity.info, key=f"chosen-{key}")
        )

    async def again(self, saved: SavedPlan) -> list[Candidate]:
        plan = self._settle(saved.plan)
        # What an earlier choice said against the description is not true of this edge.
        old = [f for f in saved.findings if not f.id.startswith("author.assumption-chosen-")]
        # Older plans hold their placement wishes as facts that nobody measured.
        claims = [f for f in old if f.id.startswith("author.assumption-place-")]
        old = [f for f in old if f not in claims]
        if claims and not plan.wishes:
            plan = plan.model_copy(update={"wishes": [Wish(text=f.detail) for f in claims]})
        notes = [*old, *self.conflicts]
        self._must_fit(plan, notes)
        if self.jobs:
            await check_workers()
        return await self._boards(plan, notes, saved.ideas)

    async def go(self) -> list[Candidate]:
        if not self.text.strip():
            raise AuthorStop("author.spec", "The description is empty")
        if len(self.text) > MAX_SPEC:
            raise AuthorStop("author.spec", f"The description is over {MAX_SPEC} characters")
        if self.jobs:
            await check_workers()
        plan, notes = await self._circuit()
        return await self._boards(plan, notes)

    async def _circuit(self) -> tuple[Plan, list[Finding]]:
        self.emit("step_started", step="spec")
        if self.layers:
            self.machine = _chosen(self.toolkit, self.machine, self.layers)
        if self.approved:
            spec = self.approved.spec
            check_refs(spec, self.blocks)
        else:
            spec = await read_spec(
                self.caller, self.text, self.machine, open_layers=not self.layers, blocks=self.blocks
            )
        self.emit("requirements", **spec.model_dump(exclude={"parts", "blocks"}))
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
        plan = Plan(
            title=spec.title,
            parts=[],
            limit=(spec.width, spec.height) if spec.width and spec.size_is == "at most" else None,
            pours=spec.pours,
        )
        stated = stated_edge(spec.width, spec.height, spec.size_is, spec.round)
        plan = self._settle(plan, spec.layers, stated)
        assumed += self.conflicts
        self.emit("step_started", step="parts")
        parts = await choose_parts(self.caller, self.toolkit, self.machine, spec.parts, self.text)
        plan = plan.model_copy(update={"parts": parts})
        if self.blocks and spec.blocks:
            plan = self.blocks.insert(plan, spec.blocks, self.toolkit, self.machine)
        parts = plan.parts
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
            cache=self.cache, blocks=self.blocks,
            supplies=self.approved.supplies if self.approved else (),
        )
        self._must_fit(plan, asked + assumed)
        # Circuit rules run again on every board, so only our own findings are carried along.
        own = [f for f in standing if f.rule.startswith("author.")]
        assumed = self._corrected(spec, plan, assumed)
        return plan, [*asked, *assumed, *own, *_doubts(plan), *_unknown_mouths(plan)]

    def _corrected(self, spec: SpecReply, plan: Plan, assumed: list[Finding]) -> list[Finding]:
        """The assumptions of the first step, each with what the circuit has now instead."""
        changed = corrections(spec.assumptions, spec.parts, plan, self.machine)
        if not changed:
            return assumed
        found = list(assumed)
        told = [f"Changed since: {text}." for text in changed.values()]
        for n, text in zip(changed, told, strict=True):
            old = spec.assumptions[n]
            found[n] = finding(
                "author.assumption", text[:160], f"{text} First assumed: {old}", Severity.info,
                key=str(n),
            )  # fmt: skip
        new = dict(zip(changed, told, strict=True))
        self.emit(
            "assumptions", changed=told,
            assumptions=[new.get(n, a) for n, a in enumerate(spec.assumptions)],
        )  # fmt: skip
        return found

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
        self.wishes = [Wish(text=t) for t in (*self.placement, *self.functional)]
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
        for d in reply.demands:
            self.wishes[d.number - 1] = Wish(
                text=self.wishes[d.number - 1].text, rules=d.rules, unmet=d.unmet
            )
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

    async def _boards(
        self, plan: Plan, notes: list[Finding], known: list[Idea] | None = None
    ) -> list[Candidate]:
        trouble: list[str] = []
        attempts: list[Candidate] = []
        unmet: list[Finding] = []
        for n in range(self.rounds):
            if attempts and self.stop():
                break
            self.emit("step_started", step="layout", round=n)
            try:
                ideas, unmet = (known, []) if known else await self._ideas(plan, trouble)
                if not known:
                    ideas = [with_rules(i, plan.blocks) for i in ideas]
                    plan = plan.model_copy(update={"wishes": self.wishes})
            except AuthorStop:
                # Only a stop gets here, and it keeps the boards of earlier rounds.
                if not attempts:
                    raise
                break
            self.emit("ideas", ideas=[i.model_dump() for i in ideas])
            self._save(plan, ideas, notes + unmet)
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
            except AuthorStop:
                if not attempts:
                    raise
                break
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
            if why == "no room":
                unmet = [*unmet, await self._no_room(plan, ideas, ranked)]
            if why in ("stopped", "no room"):
                break
            if why == "crashed":
                # A new layout cannot mend a broken module, so spend nothing more.
                break
            trouble = failures(ranked)
            self.emit("repair", round=n + 1, failures=trouble)
        notes = notes + unmet
        open_ends = [c for c in attempts if c.step == "route"]
        if self.machine.max_layers == 1 and open_ends and not any(c.legal for c in attempts):
            notes = [*notes, await self._one_layer(plan, ideas, len(attempts), open_ends)]
        if not errors_in(notes):
            await self._fill(plan, attempts)
        return self._finish(plan, sorted(attempts, key=_order), notes)

    async def _one_layer(
        self, plan: Plan, ideas: list[Idea], tried: int, found: list[Candidate]
    ) -> Finding:
        """Say that one copper layer did not carry the circuit, and whether two would."""
        best = min(found, key=lambda c: len(c.unrouted) or 1000)
        left = ", ".join(sorted({u[0] for u in best.unrouted})[:8])
        text = f"The nearest of {tried} tries leaves {left or 'some nets'} open, also with wire links."
        wide = {n: w for n, w in widths_for(plan, self.machine).items() if w > 0.3}
        if wide:
            nets = " and ".join(f"{n} ({w:.2f} mm)" for n, w in sorted(wide.items()))
            text += f" The current needs wide tracks on {nets}, which leaves less room for the rest."
        if self.asked.max_layers > 1:
            two = self.toolkit.with_layers(self.asked, 2)
            search = Search(plan, ideas, two, self.seed)
            pool = Pool(plan, ideas, two, self.toolkit, self.jobs)
            try:
                await explore(
                    search, pool, 16, lambda *_, **__: None, first_legal=True, stop=self.stop
                )
            finally:
                pool.close()
            if any(c.legal for c in search.results.values()):
                text += " On two layers it could be laid out."
        title = "No layout on one copper layer was found for this circuit"
        return finding("author.one-layer", title, text)

    async def _no_room(self, plan: Plan, ideas: list[Idea], tried: list[Candidate]) -> Finding:
        """Say that the parts do not fit, what is in the way, and a size that does work."""
        free = with_edge(plan.model_copy(update={"limit": None}), Outline())
        search = Search(free, ideas, self.machine, self.seed)
        pool = Pool(free, ideas, self.machine, self.toolkit, self.jobs)
        try:
            await explore(search, pool, 24, lambda *_, **__: None, first_legal=True, stop=self.stop)
        finally:
            pool.close()
        best = search.ranked()[0] if search.results else None
        way = "; ".join(f.title for f in errors_in(tried[0].findings)[:3])
        text = f"The nearest of {len(tried)} tries failed because: {way}."
        if best and best.legal:
            wide, high = size_of(best.design.board.outline[0])
            text += f" With a free edge the parts fitted on {wide:.1f} x {high:.1f} mm."
        size = f"{plan.width:g} x {plan.height:g} mm"
        return finding("author.no-room", f"The parts do not fit on {size}", text)

    def _save(self, plan: Plan, ideas: list[Idea], notes: list[Finding]) -> None:
        if self.on_plan is None:
            return
        saved = SavedPlan(
            plan=plan, ideas=ideas, findings=notes, outline=plan.outline,
            layers=self.machine.max_layers,
        )  # fmt: skip
        try:
            self.on_plan(saved.model_dump(mode="json"))
        except Exception:
            log.exception("on_plan failed")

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
            faults += errors_in(thin_copper(plan, design, self.machine, self.toolkit))
            if planes_of(c.design.board):
                faults += [
                    finding("author.plane-split", f"The filled plane does not join {n}", key=n)
                    for n in self.toolkit.unjoined(design, self.machine)
                ]
            if not faults:
                c.design = design
                if net_gaps(design) or load_contacts(plan):
                    kept = [f for f in c.findings if f.rule not in VOLTAGE_RULES]
                    c.findings = kept + voltage_findings(design, plan.facts, self.toolkit)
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
                first = errors_in(notes)[0]
                own = first.rule in ("author.no-room", "author.one-layer")
                c.lost_because = ("" if own else "The board does not meet the description: ") + first.title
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


def _layers(count: int) -> str:
    return f"{count} copper layer{'s' * (count > 1)}"


def _chosen(toolkit: Toolkit, machine: Machine, layers: int) -> Machine:
    try:
        return toolkit.with_layers(machine, layers)
    except ValueError as e:
        raise AuthorStop("author.impossible", "This layer count cannot be made", str(e)) from None


def _doubts(plan: Plan) -> list[Finding]:
    return [
        finding(
            "author.assumed-size", f"Check the size of {p.ref} before buying it",
            f"Footprint {p.source}: {p.doubt}. The assumption was wrong or the part differs.",
            Severity.warning, p.ref, locations=[{"ref": p.ref}],
        )
        for p in plan.parts if p.doubt
    ] + [
        finding(
            "author.stand-in", f"{p.ref} is a pin header, because no fitting switch was found",
            f"Connect a switch to its {len(p.numbers)} pins with wires, or choose a real switch and "
            "build again.", Severity.warning, p.ref, locations=[{"ref": p.ref}],
        )
        for p in plan.parts if p.stand_in
    ] + [
        finding(
            "author.unnamed-pins",
            f"Nobody knows what pin{'s' * (len(open_pins) > 1)} {listed(open_pins)} of {p.ref} "
            f"({p.value[:40]}) {'do' if len(open_pins) > 1 else 'does'}",
            "The library does not name them, so their wiring is a guess. Compare them with the "
            "datasheet before you order.",
            Severity.warning, p.ref, locations=[{"ref": p.ref, "pin": n} for n in open_pins],
        )
        for p in plan.parts if (open_pins := _open_pins(plan, p))
    ]  # fmt: skip


def _open_pins(plan: Plan, part: PlanPart) -> list[str]:
    known = plan.facts.get(part.ref)
    told = {x.number for x in known.pins if x.name} if known else set()
    return [n for n in part.unnamed if n not in told]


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
