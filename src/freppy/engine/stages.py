from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .. import __version__
from ..models import Design, Finding, FindingStatus, PartFacts, Run, RunStatus, Severity, StageName
from .cache import user_cache
from .context import Context
from .errors import BudgetExceeded
from .findings import NOT_VERIFIED, find, grounded, normalise, unresolved
from .inputs import datasheet_files, design_files, hash_files
from .repair import Repairer, RepairResult, add_new, run_checks, still_claimed
from .store import digest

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
# Parts of the budget that must not be exceeded once the stage ends; verification gets the rest.
SHARES = {StageName.review: 0.4, StageName.facts: 0.8}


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
    missing = [
        s
        for s in required(run)
        if run.stages.get(s) != RunStatus.passed and not (before_report and s == StageName.report)
    ]
    if missing:
        return RunStatus.error, "stages that did not complete: " + ", ".join(missing)
    if gaps := [f.title for f in run.findings if f.is_gap]:
        return RunStatus.error, "not everything was checked: " + "; ".join(gaps)
    if unresolved(run.findings, severity="error"):
        return RunStatus.failed, None
    return RunStatus.passed, None


def needs_repairs(run: Run) -> bool:
    return run.status == RunStatus.passed and any(
        f.severity == "error" and f.status == FindingStatus.fixed for f in run.findings
    )


def skip_reason(ctx: Context, stage: StageName) -> str | None:
    """Why a stage cannot run, given what earlier stages produced."""
    if stage == StageName.report:
        return None
    if ctx.stop and stage != StageName.checks:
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


def _cache(ctx: Context) -> Path:
    cache = ctx.store.dir.parent.parent / "cache"
    cache.mkdir(exist_ok=True)
    return cache


def _supported(call: Callable[..., Any], **options: Any) -> dict[str, Any]:
    known = inspect.signature(call).parameters
    return {name: value for name, value in options.items() if name in known}


def _others(ctx: Context) -> list[str]:
    """Ids that a code check may not take."""
    return [f.id for f in ctx.run.findings if f.origin != "check"]


def _claims(ctx: Context) -> list[Finding]:
    return [f for f in unresolved(ctx.run.findings) if f.origin != "native"]


async def facts(ctx: Context, path: Path) -> Result:
    # Without facts first, so these findings are safe and show which parts matter.
    early = await run_checks(ctx, ctx.design)
    for finding in normalise(early, "check", _others(ctx)):
        if not finding.is_gap:
            ctx.put(finding)
    cache, gather = _cache(ctx), ctx.modules.gather_facts
    options = _supported(
        gather,
        claims=[f.model_copy(deep=True) for f in _claims(ctx)],
        budget_usd=ctx.worker.left(),
        shared=user_cache(),
    )
    try:
        found = await gather(ctx.design, ctx.worker, cache, **options)
    except BudgetExceeded:
        if not ctx.worker.capped:
            raise
        found = {}
    notes = await asyncio.to_thread(ctx.modules.facts_notes, ctx.design, found, cache)
    summary = f"facts for {len(found)} of {plural(len(ctx.design.parts), 'part')}"
    if ctx.worker.capped:
        short = "Reading datasheets reached its share of the budget"
        notes = [f"{short}: {summary}. Raise the budget and resume to read more.", *notes]
        summary += "; stopped at its share of the budget"
    ctx.state.facts_notes = notes
    return Result({ref: f.model_dump(mode="json") for ref, f in found.items()}, summary)


def restore_facts(ctx: Context, output: Any) -> None:
    ctx.facts = {ref: PartFacts.model_validate(f) for ref, f in output.items()}
    ctx.run.not_checked = list(ctx.state.facts_notes)


async def checks(ctx: Context, path: Path) -> Result:
    found = await run_checks(ctx, ctx.design)
    found = normalise(found, "check", _others(ctx))
    crashed = [f.title for f in found if f.is_gap]
    if crashed:
        raise Incomplete("; ".join(crashed), dump(found))
    return Result(dump(found), plural(len(found), "finding"))


def restore_checks(ctx: Context, output: Any) -> None:
    restore_findings(ctx, output)
    kept = {f["id"] for f in output}
    for finding in list(ctx.run.findings):
        if finding.origin == "check" and finding.id not in kept:
            note = "Withdrawn: the check no longer reports it now that the datasheet facts are known."
            update = {"status": FindingStatus.dismissed, "verdict": note}
            ctx.put(finding.model_copy(update=update))


async def review(ctx: Context, path: Path) -> Result:
    options = _supported(
        ctx.modules.review,
        native=[f for f in ctx.run.findings if f.origin == "native" and not f.is_gap],
        cache=_cache(ctx),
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
    """Claims are listed at once, so none is lost if verification never runs."""
    for claim in parse(output):
        if not claim.is_gap:
            claim.verdict = f"{NOT_VERIFIED}: this claim was not checked a second time."
        ctx.put(claim)


async def verify(ctx: Context, path: Path) -> Result:
    found = parse(ctx.outputs[StageName.review])
    claims = [f for f in found if not f.is_gap]
    gaps = [f for f in found if f.is_gap]
    if not claims:
        return Result(dump(gaps), "nothing to verify")
    confirmed = await ctx.modules.verify(ctx.design, ctx.facts, claims, ctx.worker)
    by_id = {f.id: f for f in confirmed}
    judged, refuted, silent = gaps, 0, 0
    for claim in claims:
        # Only claims that were put to the verifier may come back.
        answer = by_id.get(claim.id)
        status = FindingStatus.open
        if answer is None:
            silent += 1
            note = f"{NOT_VERIFIED}: the verifier gave no answer."
            answer = claim.model_copy(update={"verdict": note})
        elif ctx.modules.is_unverified(answer):
            silent += 1
        elif answer.status == FindingStatus.dismissed:
            refuted += 1
            status = FindingStatus.dismissed
        judged.append(answer.model_copy(update={"origin": "review", "status": status}))
    summary = f"{len(claims) - refuted - silent} of {plural(len(claims), 'claim')} stand"
    if refuted:
        summary += f", {refuted} refuted"
    if silent:
        raise Incomplete(f"{summary}, {silent} could not be checked", dump(judged))
    return Result(dump(judged), summary)


def restore_findings(ctx: Context, output: Any) -> None:
    for finding in parse(output):
        ctx.put(finding)


async def repair(ctx: Context, path: Path) -> Result:
    result = await Repairer(ctx).run()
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


def _facts_inputs(ctx: Context, path: Path) -> Any:
    sheets = hash_files(datasheet_files(ctx.design, path))
    config, claims = ctx.run.config, ctx.outputs.get(StageName.review) or []
    return [ctx.outputs[StageName.ingest], sheets, claims, config.model, config.worker]


def _model_inputs(*names: str) -> Callable[[Context, Path], Any]:
    return lambda ctx, path: [
        *(ctx.outputs.get(n) for n in names),
        ctx.run.config.model,
        ctx.run.config.worker,
    ]


def _repair_inputs(ctx: Context, path: Path) -> Any:
    config = ctx.run.config
    return [
        *(ctx.outputs.get(n) for n in ("ingest", "facts")),
        ctx.run.findings,
        config.model,
        config.worker,
        config.max_repair_rounds,
        config.require_approval,
    ]


STAGES: dict[StageName, Stage] = {
    StageName.ingest: Stage(ingest, _files, restore_ingest),
    StageName.native: Stage(native, _files, restore_findings),
    StageName.facts: Stage(facts, _facts_inputs, restore_facts),
    StageName.checks: Stage(checks, _key("ingest", "facts"), restore_checks),
    StageName.review: Stage(review, _model_inputs("ingest", "native"), restore_review),
    StageName.verify: Stage(verify, _model_inputs("ingest", "facts", "review"), restore_findings),
    StageName.repair: Stage(repair, _repair_inputs, restore_repair),
    StageName.recheck: Stage(recheck, _key("facts", "repair"), restore_recheck),
}


def input_hash(ctx: Context, stage: StageName, path: Path) -> str:
    return digest(__version__, stage, STAGES[stage].inputs(ctx, path))


def source_hash(path: Path) -> str:
    return hash_files(design_files(path))
