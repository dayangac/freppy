from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .. import __version__
from ..models import (
    Design,
    Finding,
    FindingStatus,
    Part,
    PartFacts,
    Run,
    RunStatus,
    Severity,
    StageName,
)
from .cache import user_cache
from .context import Context
from .errors import BudgetExceeded
from .findings import (
    AGREED,
    NOT_VERIFIED,
    agreeing_check,
    find,
    grounded,
    normalise,
    proven_by,
    unresolved,
    unverified,
)
from .inputs import datasheet_files, design_files, hash_files
from .modules import supported
from .repair import Repairer, RepairResult, add_new, prove, run_checks, still_claimed
from .schematic import patch_schematic
from .store import State, digest

ORDER = [
    StageName.ingest,
    StageName.native,
    StageName.review,
    StageName.facts,
    StageName.checks,
    StageName.verify,
    StageName.repair,
    StageName.recheck,
    StageName.report,
]
# How the budget is split; what the review leaves goes to the facts, the reserve is untouchable.
REVIEW_SHARE = 0.4
REPAIR_RESERVE = 0.2
# What may be spent in total by the end of each stage.
CEILINGS = {StageName.review: REVIEW_SHARE, StageName.facts: 1 - REPAIR_RESERVE}
# A code check less sure than this is an open question that a datasheet may settle.
SURE = 0.8
# The review module gives this reason for parts it could not pay for.
UNREAD = "(not read, because the budget"
# Without these stages the design itself was not looked at, whatever else is known.
ESSENTIAL = (StageName.ingest, StageName.native, StageName.review, StageName.checks)


class Incomplete(Exception):
    """A stage finished with partial results; `output` is kept but the run cannot pass."""

    def __init__(self, message: str, output: Any) -> None:
        super().__init__(message)
        self.output = output


@dataclass
class Result:
    output: Any
    summary: str


@dataclass(frozen=True)
class Stage:
    run: Callable[[Context, Path], Awaitable[Result]]
    inputs: Callable[[Context, Path], Any]
    restore: Callable[[Context, Any], None]


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def dump(findings: list[Finding]) -> list[dict[str, Any]]:
    return [f.model_dump(mode="json") for f in findings]


def parse(items: list[Any]) -> list[Finding]:
    return [Finding.model_validate(i) for i in items]


def required(run: Run) -> list[StageName]:
    optional = set() if run.config.repair else {StageName.repair, StageName.recheck}
    return [s for s in ORDER if s not in optional]


def verdict(run: Run, *, before_report: bool = False) -> tuple[RunStatus, str | None]:
    doubts = [f for f in run.findings if unverified(f)]
    done = {s for s, status in run.stages.items() if status == RunStatus.passed}
    if before_report:
        done.add(StageName.report)
    # Once a person has settled every open claim, nothing is left to verify.
    if not doubts and run.stages.get(StageName.verify) == RunStatus.error:
        done.add(StageName.verify)
    missing = [s for s in required(run) if s not in done]
    notes = []
    if errors := sum(f.severity == Severity.error for f in doubts):
        notes.append(f"{plural(errors, 'unverified claim')} to check yourself")
    if missing:
        notes.append("stages that did not complete: " + ", ".join(missing))
    if gaps := [f.title for f in run.findings if f.is_gap]:
        notes.append("not everything was checked: " + "; ".join(gaps))
    if notes:
        settled = errors and not gaps and not set(missing) & set(ESSENTIAL)
        return RunStatus.failed if settled else RunStatus.error, "; ".join(notes)
    if unresolved(run.findings, severity="error"):
        return RunStatus.failed, None
    return RunStatus.passed, None


def explain(error: str | None, state: State) -> str | None:
    return f"{error}; {state.stop}" if error and state.stop else error


def needs_repairs(run: Run) -> bool:
    return run.status == RunStatus.passed and any(
        f.severity == "error" and f.status == FindingStatus.fixed for f in run.findings
    )


def _claims(ctx: Context) -> list[Finding]:
    """What code has yet to judge: the claims of the review and those a datasheet raised."""
    return parse([*(ctx.outputs.get(StageName.review) or []), *ctx.state.sheet_claims])


def _agreed(ctx: Context) -> dict[str, Finding]:
    """The code check that confirms a model claim, by claim id."""
    claims = [f for f in _claims(ctx) if not f.is_gap]
    return {c.id: f for c in claims if (f := agreeing_check(c, ctx.run.findings))}


def _free(stage: StageName) -> bool:
    """Whether a stage has something to do that costs nothing, such as reading cached facts."""
    return stage in (StageName.facts, StageName.checks, StageName.verify)


def skip_reason(ctx: Context, stage: StageName) -> str | None:
    """Why a stage cannot run, given what earlier stages produced."""
    if stage == StageName.report:
        return None
    if ctx.stop and not _free(stage):
        return ctx.stop
    if stage in (StageName.repair, StageName.recheck) and not ctx.run.config.repair:
        return "repair is turned off"
    needs = {
        StageName.facts: [StageName.ingest],
        StageName.checks: [StageName.ingest],
        StageName.review: [StageName.ingest],
        StageName.verify: [StageName.review],
        StageName.repair: [StageName.checks],
        StageName.recheck: [StageName.repair],
    }
    for need in needs.get(stage, []):
        if need not in ctx.outputs:
            return f"{need} produced no result"
    return None


def _files(ctx: Context, path: Path) -> Any:
    return ctx.outputs["files"]


async def ingest(ctx: Context, path: Path) -> Result:
    design = await asyncio.to_thread(ctx.modules.load, path)
    if not design.parts:
        raise ValueError("the design has no parts")
    board = "with a board layout" if design.board else "without a board layout"
    summary = f"{plural(len(design.parts), 'part')}, {plural(len(design.nets), 'net')}, {board}"
    return Result(design.model_dump(mode="json"), summary)


def restore_ingest(ctx: Context, output: Any) -> None:
    ctx.design = Design.model_validate(output)


async def native(ctx: Context, path: Path) -> Result:
    raw = await asyncio.to_thread(ctx.modules.native_checks, path)
    found = normalise(raw, "native")
    if blocked := [f"{f.title}: {f.detail}" for f in found if f.is_gap]:
        raise Incomplete("; ".join(blocked), dump(found))
    parts = [
        f"{n} {severity}"
        for severity in Severity
        if (n := sum(f.severity == severity for f in found))
    ]
    detail = f": {', '.join(parts)}" if parts else ""
    return Result(dump(found), plural(len(found), "finding") + detail)


def _others(ctx: Context) -> list[str]:
    """Ids that a code check may not take."""
    return [f.id for f in ctx.run.findings if f.origin != "check"]


def open_questions(findings: list[Finding]) -> list[Finding]:
    """Findings that a datasheet can still confirm, refute or change in severity."""
    out = []
    for f in unresolved(findings):
        if f.origin == "check" and f.confidence < SURE:
            out.append(f)
        # A claim that quotes a datasheet page brings its own proof.
        elif f.origin == "review" and not any(c.page is not None for c in f.evidence):
            out += [] if agreeing_check(f, findings) else [f]
    return out


def _unchecked(ctx: Context, found: dict[str, PartFacts], cache: Path) -> list[str]:
    """Parts that should have facts, which are those that the notes speak of, but have none."""

    def noted(part: Part) -> bool:
        alone = ctx.design.model_copy(update={"parts": [part]})
        return bool(ctx.modules.facts_notes(alone, found, cache))

    return [p.ref for p in ctx.design.parts if p.ref not in found and noted(p)]


def _contradictions(ctx: Context, cache: Path) -> list[Finding]:
    """What the datasheets contradict, without what the review already claims."""
    known = {
        (f.rule, loc.ref)
        for f in ctx.run.findings
        if f.origin == "review"
        for loc in f.locations
    }
    found = [
        f
        for f in ctx.modules.facts_findings(ctx.design, cache)
        if not any((f.rule, loc.ref) in known for loc in f.locations)
    ]
    return normalise(found, "review", (f.id for f in ctx.run.findings))


def out_of_budget(ctx: Context) -> bool:
    """Whether more budget would have let the facts stage read more."""
    short = any(UNREAD in note for note in ctx.state.facts_notes)
    return short or ctx.worker.capped or ctx.worker.refused


async def facts(ctx: Context, path: Path) -> Result:
    state = ctx.state
    state.unchecked, state.facts_notes, state.early_checks = [], [], []
    state.sheet_claims = []
    # Without facts first, so these findings are safe and show which parts matter.
    early = await run_checks(ctx, ctx.design)
    early = [f for f in normalise(early, "check", _others(ctx)) if not f.is_gap]
    state.early_checks = dump(early)
    for finding in early:
        ctx.put(finding, by=StageName.checks)
    asked = [f.model_copy(deep=True) for f in open_questions(ctx.run.findings)]
    cache, gather = ctx.cache(), ctx.modules.gather_facts
    deep, found = ctx.run.config.deep, {}
    # What can settle a finding is read before the rest, in case the budget runs out.
    turns = [asked, None] if deep and asked else [None if deep else asked]
    for claims in turns:
        options = supported(
            gather, claims=claims, budget_usd=ctx.worker.left(), shared=user_cache()
        )
        try:
            found |= await gather(ctx.design, ctx.worker, cache, **options)
        except BudgetExceeded:
            break
    notes = ctx.modules.facts_notes
    state.facts_notes = await asyncio.to_thread(notes, ctx.design, found, cache)
    state.unchecked = await asyncio.to_thread(_unchecked, ctx, found, cache)
    state.sheet_claims = dump(await asyncio.to_thread(_contradictions, ctx, cache))
    summary = f"facts for {len(found)} of {plural(len(ctx.design.parts), 'part')}"
    if not deep:
        summary += f", {plural(len(asked), 'open question')}"
    if state.sheet_claims:
        summary += f", {plural(len(state.sheet_claims), 'contradiction')}"
    if out_of_budget(ctx):
        summary += "; stopped by the budget"
    return Result({ref: f.model_dump(mode="json") for ref, f in found.items()}, summary)


def restore_facts(ctx: Context, output: Any) -> None:
    for finding in parse(ctx.state.early_checks):
        ctx.put(finding, by=StageName.checks)
    _list_claims(ctx, ctx.state.sheet_claims)
    ctx.facts = {ref: PartFacts.model_validate(f) for ref, f in output.items()}
    ctx.run.not_checked = list(ctx.state.facts_notes)
    ctx.run.unchecked_parts = list(ctx.state.unchecked)


async def checks(ctx: Context, path: Path) -> Result:
    found = await run_checks(ctx, ctx.design)
    found = normalise(found, "check", _others(ctx))
    crashed = [f.title for f in found if f.is_gap]
    if crashed:
        raise Incomplete("; ".join(crashed), dump(found))
    return Result(dump(found), plural(len(found), "finding"))


def restore_checks(ctx: Context, output: Any) -> None:
    for finding in parse(output):
        # The findings without facts are known by now, so any difference is owed to the facts.
        alone = finding.is_gap or not ctx.facts
        ctx.put(finding, by=StageName.checks if alone else StageName.facts)
    kept = {f["id"] for f in output}
    for finding in list(ctx.run.findings):
        if finding.origin == "check" and finding.id not in kept:
            note = (
                "Withdrawn: the check no longer reports it now that the datasheet facts are known."
            )
            update = {"status": FindingStatus.dismissed, "verdict": note}
            ctx.put(finding.model_copy(update=update), by=StageName.facts)


async def review(ctx: Context, path: Path) -> Result:
    options = supported(
        ctx.modules.review,
        native=[f for f in ctx.run.findings if f.origin == "native" and not f.is_gap],
        cache=ctx.cache(),
        shared=user_cache(),
    )
    raw = await ctx.modules.review(ctx.design, ctx.facts, ctx.worker, **options)
    claims = normalise(raw, "review", (f.id for f in ctx.run.findings))
    kept = [f for f in claims if grounded(f, ctx.design)]
    gaps = [f.title for f in kept if f.is_gap]
    summary = plural(len(kept) - len(gaps), "claim")
    if len(kept) != len(claims):
        summary += f", {len(claims) - len(kept)} dropped without evidence"
    if gaps:
        raise Incomplete(f"{summary}; {'; '.join(gaps)}", dump(kept))
    return Result(dump(kept), summary)


def restore_review(ctx: Context, output: Any) -> None:
    _list_claims(ctx, output)


def _list_claims(ctx: Context, claims: list[Any]) -> None:
    """Claims are listed at once, so none is lost if the run ends before they are judged."""
    for claim in parse(claims):
        if not claim.is_gap:
            why = "the quotes of this claim were not compared with the datasheets."
            claim.verdict = f"{NOT_VERIFIED}: {why}"
        ctx.put(claim)


async def verify(ctx: Context, path: Path) -> Result:
    """Says what each claim rests on. Code does this alone; no model is asked."""
    found = _claims(ctx)
    claims = [f for f in found if not f.is_gap]
    gaps = [f for f in found if f.is_gap]
    if not claims:
        return Result(dump(gaps), "nothing to verify")
    agreed = _agreed(ctx)
    pairs = [*(c for c in claims if c.id in agreed), *{f.id: f for f in agreed.values()}.values()]
    judged = gaps + [f.model_copy(update={"verdict": AGREED, "proof": "code"}) for f in pairs]
    claims = [c for c in claims if c.id not in agreed]
    answers = {f.id: f for f in await prove(ctx, ctx.design, claims)} if claims else {}
    alone = 0
    for claim in claims:
        proof = proven_by(answers[claim.id])
        alone += proof == "model"
        known = {"origin": "review", "status": FindingStatus.open, "proof": proof}
        judged.append(answers[claim.id].model_copy(update=known))
    quoting = len(claims) - alone
    summary = f"{quoting} of {plural(len(claims), 'claim')} quote{'s' * (quoting == 1)} a datasheet"
    if alone:
        summary += f", {alone} rest{'s' * (alone == 1)} on the model alone"
    if agreed:
        known = f"{plural(len(agreed), 'claim')} confirmed by code checks"
        summary = f"{known}, {summary}" if claims else known
    return Result(dump(judged), summary)


def restore_findings(ctx: Context, output: Any) -> None:
    for finding in parse(output):
        ctx.put(finding)


async def repair(ctx: Context, path: Path) -> Result:
    result = await Repairer(ctx).run()
    if result.accepted:
        folder = ctx.store.dir / "schematic"
        result.schematic = await asyncio.to_thread(
            patch_schematic, ctx.modules, ctx.design, result.design, folder
        )
    waiting = [a for a in result.attempts if a.outcome == "needs_human"]
    refused = [a for a in result.attempts if a.outcome not in ("accepted", "needs_human")]
    summary = f"{plural(len(result.accepted), 'repair')} accepted"
    if waiting:
        summary += f", {len(waiting)} waiting for a human decision"
    if refused:
        summary += f", {plural(len(refused), 'attempt')} not applied"
    return Result(result.model_dump(mode="json"), summary)


def restore_repair(ctx: Context, output: Any) -> None:
    result = RepairResult.model_validate(output)
    ctx.repaired = result.design if result.accepted else None
    ctx.run.repairs = result.public()
    for finding in result.findings:
        ctx.put(finding)


class Recheck(BaseModel):
    findings: list[Finding] = []
    rechecked: list[str] = []
    not_rechecked: list[str] = []


async def recheck(ctx: Context, path: Path) -> Result:
    """Judge the final design once more, because each repair was only judged on its own."""
    result = RepairResult.model_validate(ctx.outputs[StageName.repair])
    before = {f.id: f for f in ctx.run.findings}
    after = await run_checks(ctx, result.design)
    add_new(ctx, after)
    done = Recheck()
    last = result.accepted[-1] if result.accepted else None
    proven = {last.finding_id, *last.also_fixed} if last else set()
    for finding in list(ctx.run.findings):
        if finding.origin == "check":
            done.rechecked.append(finding.id)
            if finding.status in ("open", "fix_failed") and not find(finding, after):
                ctx.put(finding.model_copy(update={"status": FindingStatus.fixed}))
        elif finding.origin == "review" and finding.status == FindingStatus.fixed:
            # The last accepted repair was verified on exactly this design.
            if finding.id not in proven and await still_claimed(ctx, result.design, finding):
                ctx.put(finding.model_copy(update={"status": FindingStatus.fix_failed}))
            done.rechecked.append(finding.id)
        elif result.accepted and finding.status != FindingStatus.dismissed:
            done.not_rechecked.append(finding.id)
    done.findings = [f.model_copy(deep=True) for f in ctx.run.findings]
    returned = [f.id for f in ctx.run.findings if f != before.get(f.id)]
    summary = f"{plural(len(done.rechecked), 'finding')} rechecked"
    if done.not_rechecked:
        summary += f", {len(done.not_rechecked)} could not be"
    if returned:
        summary += f", {len(returned)} changed"
    return Result(done.model_dump(mode="json"), summary)


def restore_recheck(ctx: Context, output: Any) -> None:
    for finding in Recheck.model_validate(output).findings:
        ctx.put(finding)


def _key(*names: str) -> Callable[[Context, Path], Any]:
    return lambda ctx, path: [ctx.outputs.get(n) for n in names]


def _models(ctx: Context) -> list[Any]:
    config = ctx.run.config
    jobs = {job: choice.model_dump() for job, choice in config.jobs.items()}
    return [config.model, config.worker, *([jobs] if jobs else [])]


def _facts_inputs(ctx: Context, path: Path) -> Any:
    sheets = hash_files(datasheet_files(ctx.design, path))
    config, claims = ctx.run.config, ctx.outputs.get(StageName.review) or []
    asked = "deep" if config.deep else ["on demand", claims]
    return [ctx.outputs[StageName.ingest], sheets, asked, *_models(ctx)]


def _model_inputs(*names: str) -> Callable[[Context, Path], Any]:
    return lambda ctx, path: [
        *(ctx.outputs.get(n) for n in names),
        *_models(ctx),
    ]


def _verify_inputs(ctx: Context, path: Path) -> Any:
    asked = _model_inputs("ingest", "facts", "checks", "review")(ctx, path)
    # A datasheet that is added later may prove a quote.
    return [*asked, hash_files(datasheet_files(ctx.design, path)), *ctx.state.sheet_claims]


def _repair_inputs(ctx: Context, path: Path) -> Any:
    config = ctx.run.config
    return [
        *(ctx.outputs.get(n) for n in ("ingest", "facts")),
        ctx.run.findings,
        *_models(ctx),
        config.max_repair_rounds,
        config.require_approval,
    ]


STAGES: dict[StageName, Stage] = {
    StageName.ingest: Stage(ingest, _files, restore_ingest),
    StageName.native: Stage(native, _files, restore_findings),
    StageName.facts: Stage(facts, _facts_inputs, restore_facts),
    StageName.checks: Stage(checks, _key("ingest", "facts"), restore_checks),
    StageName.review: Stage(review, _model_inputs("ingest", "native"), restore_review),
    StageName.verify: Stage(verify, _verify_inputs, restore_findings),
    StageName.repair: Stage(repair, _repair_inputs, restore_repair),
    StageName.recheck: Stage(recheck, _key("facts", "repair"), restore_recheck),
}


def input_hash(ctx: Context, stage: StageName, path: Path) -> str:
    rules = ctx.modules.rules()
    asked = [rules.limits.model_dump()] if rules else []
    return digest(__version__, stage, STAGES[stage].inputs(ctx, path), *asked)


def source_hash(path: Path) -> str:
    return hash_files(design_files(path))
