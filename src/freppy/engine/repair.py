from __future__ import annotations

import asyncio
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ..interfaces import WorkerError
from ..models import Cite, Design, Finding, FindingStatus, Fix, RepairAttempt
from .cache import user_cache
from .changes import cuts_subject, only_removes, removals
from .context import Context
from .errors import BudgetExceeded
from .fills import copy_design, without_fills
from .findings import (
    CHECK_FAILED,
    RANK,
    UNRESOLVED,
    clusters,
    dismissal_key,
    find,
    introduced,
    normalise,
    overlap,
    proven_by,
    quoted,
    same,
    unresolved,
    unverified,
)
from .layout import Layout, NotCarried
from .modules import supported
from .schematic import SchematicResult
from .store import digest


class Outcome(StrEnum):
    accepted = "accepted"
    rejected = "rejected"
    rolled_back = "rolled_back"
    no_fix = "no_fix"
    needs_human = "needs_human"


REMOVAL = (
    "this only removes parts or connections, which can silence a check without curing the fault"
)
MODEL_ONLY = "only the model says so"

UNCHECKED = "nobody has checked whether the quote supports the claim"

CIRCUIT_ONLY = "circuit fixed, layout not updated"


class Attempt(RepairAttempt):
    # Snapshots of older runs hold fields that are gone.
    model_config = ConfigDict(extra="ignore")

    also_fixed: list[str] = Field(default_factory=list)
    removes: list[str] = Field(default_factory=list)
    layout_note: str = ""

    @property
    def label(self) -> str:
        text = self.reason
        if self.layout != "none":
            done = "circuit and layout fixed" if self.layout == "updated" else CIRCUIT_ONLY
            text = f"{done}: {self.layout_note}"
        return f"{text} (contains a removal: {', '.join(self.removes)})" if self.removes else text


class RepairResult(BaseModel):
    design: Design
    findings: list[Finding] = []
    attempts: list[Attempt] = []
    schematic: SchematicResult | None = None

    def public(self) -> list[RepairAttempt]:
        private = {"also_fixed", "removes", "layout_note", "reason"}
        return [
            RepairAttempt(**a.model_dump(exclude=private), reason=a.label) for a in self.attempts
        ]

    @property
    def accepted(self) -> list[Attempt]:
        return [a for a in self.attempts if a.outcome == Outcome.accepted]


class Repairer:
    def __init__(self, ctx: Context) -> None:
        assert ctx.design is not None
        self.ctx = ctx
        self.result = RepairResult(design=ctx.design)
        self.layout = Layout(ctx)
        self._tried: dict[str, set[str]] = {}
        self._settled: set[str] = set()

    async def run(self) -> RepairResult:
        for round_ in range(1, self.ctx.run.config.max_repair_rounds + 1):
            groups = clusters(self._targets())
            if not groups:
                break
            for group in groups:
                await self._repair_group([f.id for f in group], round_)
                if self.ctx.worker.exceeded:
                    return self._done()
        return self._done()

    async def _repair_group(self, group: list[str], round_: int) -> None:
        """Apply at most one repair, then leave what it did not solve to the next round."""
        for finding_id in group:
            finding = self.ctx.finding(finding_id)
            # An earlier repair or the user may have settled it meanwhile.
            if finding is None or finding.status not in UNRESOLVED or finding_id in self._settled:
                continue
            outcome = await self._attempt(finding, round_, group)
            if outcome == Outcome.accepted:
                await self._recheck_related(group)
                return await self._carry_to_layout(finding_id)
            if outcome == Outcome.rejected:
                self._settled.update(group)
            if outcome in (None, Outcome.rejected):
                return

    async def _carry_to_layout(self, finding_id: str) -> None:
        attempt = self.result.attempts[-1]
        if self.ctx.design.board is None:
            return
        try:
            finding = self.ctx.finding(finding_id)
            attempt.layout_note = await self.layout.carry(finding, attempt.fix, self.result.design)
            attempt.layout = "updated"
        except Exception as exc:  # noqa: BLE001
            attempt.layout = "not_updated"
            kind = "" if isinstance(exc, NotCarried) else f"{type(exc).__name__}: "
            attempt.layout_note = f"{kind}{exc}"
        else:
            self.result.design = self.ctx.repaired = self.layout.current
        self.ctx.run.repairs = self.result.public()
        self.ctx.partial = self._dump
        self.ctx.log(f"repair {finding_id}: {attempt.label}")

    async def _recheck_related(self, group: list[str]) -> None:
        attempt = self.result.attempts[-1]
        for finding_id in group:
            other = self.ctx.finding(finding_id)
            if other is None or other.origin != "review" or other.status not in UNRESOLVED:
                continue
            try:
                if await still_claimed(self.ctx, self.result.design, other):
                    continue
            except WorkerError:
                continue
            current = self.ctx.finding(finding_id)
            if current and current.status in UNRESOLVED:
                self.ctx.put(current.model_copy(update={"status": FindingStatus.fixed}))
                attempt.also_fixed.append(finding_id)
                self.ctx.partial = self._dump

    def _dump(self) -> dict:
        return self._done().model_dump(mode="json")

    def _done(self) -> RepairResult:
        self.result.findings = [f.model_copy(deep=True) for f in self.ctx.run.findings]
        return self.result

    def _targets(self) -> list[Finding]:
        # Native findings are left out because ERC/DRC cannot judge the edited copy.
        return [
            f
            for f in unresolved(self.ctx.run.findings)
            if f.origin != "native"
            and f.id not in self._settled
            and not unverified(f)
        ]

    def _record(
        self, finding: Finding, round_: int, outcome: Outcome, reason: str, **extra
    ) -> Outcome:
        attempt = Attempt(
            finding_id=finding.id, round=round_, outcome=outcome.value, reason=reason, **extra
        )
        self.result.attempts.append(attempt)
        self.ctx.run.repairs = self.result.public()
        if outcome != Outcome.rolled_back:
            self._settled.add(finding.id)
        self.ctx.partial = self._dump
        self.ctx.log(f"repair {finding.id}: {outcome.value.replace('_', ' ')}: {reason}")
        return outcome

    async def _attempt(self, finding: Finding, round_: int, group: list[str]) -> Outcome | None:
        """Try one repair. None means the budget ran out before there was one."""
        tried = self._tried.setdefault(finding.id, set())
        fix, proposed = finding.fix, False
        if fix is None or not fix.edits or digest(fix) in tried:
            proposed = True
            try:
                fix = await self._propose(finding)
            except BudgetExceeded:
                return None
            except Exception as exc:  # noqa: BLE001
                return self._record(finding, round_, Outcome.no_fix, f"proposal failed: {exc}")
        if fix is None or not fix.edits:
            return self._record(finding, round_, Outcome.no_fix, "no repair was proposed")
        if digest(fix) in tried:
            reason = "the same repair was proposed again"
            return self._record(finding, round_, Outcome.no_fix, reason, fix=fix)
        tried.add(digest(fix))
        finding = self.ctx.put(finding.model_copy(update={"fix": fix}))

        try:
            design = await self._edited(finding, fix, proposed)
        except Exception as exc:  # noqa: BLE001
            return self._roll_back(finding, round_, fix, f"{type(exc).__name__}: {exc}")
        base = self.result.design
        removes = removals(base, design, fix.edits)
        caution = ""
        if only_removes(base, design, fix.edits):
            caution = REMOVAL
        elif removes:
            caution = f"this contains a removal: it {', '.join(removes)}"
        model_only = finding.proof == "model"
        if not self.ctx.run.config.require_approval:
            about = [f for f in self.ctx.run.findings if f.id in group]
            reasons = [MODEL_ONLY] if model_only else []
            if caution == REMOVAL or cuts_subject(base, design, about):
                reasons.append(caution or REMOVAL)
            if reasons:
                why = "; ".join(reasons)
                return self._record(finding, round_, Outcome.needs_human, why, fix=fix)
            if finding.proof == "datasheet":
                doubt = await self._second_look(finding)
                current = self.ctx.finding(finding.id)
                if current is None or current.status == FindingStatus.dismissed:
                    reason = "the finding was dismissed"
                    return self._record(finding, round_, Outcome.rejected, reason, fix=fix)
                if doubt:
                    return self._record(finding, round_, Outcome.needs_human, doubt, fix=fix)
                finding = current
        doubts = [MODEL_ONLY] if model_only else []
        if finding.proof == "datasheet" and (cite := quoted(finding)):
            doubts.append(self._about_quote(finding, cite))
        caution = "; ".join([*doubts, *([caution] if caution else [])])
        if not await self._approved(finding, fix, caution):
            current = self.ctx.finding(finding.id)
            dismissed = current is not None and current.status == FindingStatus.dismissed
            reason = "the finding was dismissed" if dismissed else "the repair was not approved"
            return self._record(finding, round_, Outcome.rejected, reason, fix=fix)

        after: list[Finding] = []
        try:
            problem, after = await self._trial(finding, design)
        except BudgetExceeded:
            problem = "the budget ran out before the repair could be verified"
        except Exception as exc:  # noqa: BLE001
            problem = f"{type(exc).__name__}: {exc}"
        current = self.ctx.finding(finding.id)
        if current is None or current.status == FindingStatus.dismissed:
            reason = "the finding was dismissed"
            return self._record(finding, round_, Outcome.rejected, reason, fix=fix)
        if problem:
            return self._roll_back(finding, round_, fix, problem)
        return self._accept(finding, fix, round_, design, after, removes)

    def _roll_back(self, finding: Finding, round_: int, fix: Fix, problem: str) -> Outcome:
        self.ctx.put(finding.model_copy(update={"status": FindingStatus.fix_failed}))
        return self._record(finding, round_, Outcome.rolled_back, problem, fix=fix)

    def _look_key(self, finding: Finding) -> str:
        ctx = self.ctx
        board = without_fills(ctx.design)
        return digest("second look", ctx.run.config.model, board, dismissal_key(finding))

    async def _second_look(self, finding: Finding) -> str | None:
        """Why the quote alone does not allow a repair that nobody approves, or None."""
        ctx, key = self.ctx, self._look_key(finding)
        if key in ctx.state.proposals:
            answer = Finding.model_validate(ctx.state.proposals[key])
        else:
            edited = bool(self.result.accepted)
            try:
                answer = await answer_on(ctx, self.result.design, finding, changed=edited)
            except BudgetExceeded as exc:
                return f"the verifier could not be asked: {exc}"
            except Exception as exc:  # noqa: BLE001
                return f"the verifier gave no answer: {exc}"
            ctx.state.proposals[key] = answer.model_dump(mode="json")
            ctx.store.save_state(ctx.state)
        current = ctx.finding(finding.id)
        if current and current.status in UNRESOLVED:
            known = {"verdict": answer.verdict, "confidence": answer.confidence}
            if not (doubt := unconfirmed(answer)):
                known["evidence"] = answer.evidence
            ctx.put(current.model_copy(update=known))
            return doubt
        return unconfirmed(answer)

    def _about_quote(self, finding: Finding, cite: Cite) -> str:
        """What a person should know before relying on the page that the review quotes."""
        saved = self.ctx.state.proposals.get(self._look_key(finding))
        looked = UNCHECKED
        if saved:
            answer = Finding.model_validate(saved)
            looked = unconfirmed(answer) or "the verifier confirmed the claim"
        text = " ".join(cite.quote.split())
        text = f"{text[:297]}..." if len(text) > 300 else text
        return f'the review quotes {Path(cite.source).name} p. {cite.page}: "{text}"; {looked}'

    async def _propose(self, finding: Finding) -> Fix | None:
        ctx = self.ctx
        failures = [a.reason for a in self.result.attempts if a.finding_id == finding.id and a.fix]
        related = [
            f"{f.title}: {f.detail}"
            for f in unresolved(ctx.run.findings)
            if f.id != finding.id
            and f.origin != "native"
            and overlap(f, finding)
            # Unasked, a repair may not grow to suit what no code has found.
            and (ctx.run.config.require_approval or f.proof == "code")
        ]
        note = ""
        if related:
            note += "\n\nRelated findings, to be solved by the same repair: " + "; ".join(related)
        if failures:
            note += "\n\nEarlier repair attempts were rejected: " + "; ".join(failures)
        asked = finding
        if note:
            asked = finding.model_copy(update={"detail": finding.detail + note, "fix": None})
        key = digest("proposal", ctx.run.config.model, without_fills(self.result.design), asked)
        if key in ctx.state.proposals:
            saved = ctx.state.proposals[key]
            return Fix.model_validate(saved) if saved else None
        fix = await ctx.modules.propose_fix(self.result.design, ctx.facts, asked, ctx.worker)
        ctx.state.proposals[key] = fix.model_dump(mode="json") if fix else None
        ctx.store.save_state(ctx.state)
        return fix

    async def _approved(self, finding: Finding, fix: Fix, caution: str) -> bool:
        ctx = self.ctx
        if not ctx.run.config.require_approval:
            return True
        key = digest("approval", without_fills(self.result.design), finding.id, fix)
        if key not in ctx.state.decisions:
            shown = fix
            if caution:
                shown = fix.model_copy(update={"summary": f"CAUTION, {caution}. {fix.summary}"})
            answer = await ctx.approval(finding.id, shown)
            ctx.state.decisions[key] = answer
            ctx.store.save_state(ctx.state)
        return ctx.state.decisions[key]

    async def _edited(self, finding: Finding, fix: Fix, proposed: bool) -> Design:
        base = self.result.design
        copy = copy_design(base)
        design = await asyncio.to_thread(self.ctx.modules.apply_edits, copy, fix.edits)
        if design == base:
            raise ValueError("the repair changes nothing")
        subjects = {loc.ref for loc in finding.locations}
        if (
            proposed
            and any(e.op == "remove_part" and e.ref in subjects for e in fix.edits)
            and not only_removes(base, design, fix.edits)
        ):
            raise ValueError("the repair removes the part the finding is about")
        return design

    async def _trial(self, finding: Finding, design: Design) -> tuple[str | None, list[Finding]]:
        """Why the edited copy is no better, or None, and the check findings on it."""
        ctx, base = self.ctx, self.result.design
        before = await run_checks(ctx, base)
        after = await run_checks(ctx, design)
        if finding.origin == "check" and (left := find(finding, after)):
            return f"the finding is still present: {left.title}", after
        crashed = [f for f in introduced(before, after) if f.rule == CHECK_FAILED]
        if crashed:
            return f"a check stops working on the edited copy: {crashed[0].title}", after
        worse = [f for f in introduced(before, after) if RANK[f.severity] >= RANK[finding.severity]]
        if worse:
            return "the repair causes: " + "; ".join(f.title for f in worse), after
        if finding.origin == "review" and (claim := await still_claimed(ctx, design, finding)):
            return f"the verifier does not clear the fault: {answer_text(claim)}", after
        return None, after

    def _accept(
        self,
        finding: Finding,
        fix: Fix,
        round_: int,
        design: Design,
        after: list[Finding],
        removes: list[str],
    ) -> Outcome:
        ctx = self.ctx
        self.result.design = ctx.repaired = design
        ctx.put(finding.model_copy(update={"status": FindingStatus.fixed}))
        also = []
        for other in list(ctx.run.findings):
            if other.origin != "check" or other.status not in UNRESOLVED:
                continue
            if not find(other, after):
                ctx.put(other.model_copy(update={"status": FindingStatus.fixed}))
                also.append(other.id)
        add_new(ctx, after)
        return self._record(
            finding,
            round_,
            Outcome.accepted,
            fix.summary or "repair verified",
            fix=fix,
            also_fixed=also,
            removes=removes,
        )


async def run_checks(ctx: Context, design: Design) -> list[Finding]:
    copy = copy_design(design)
    return normalise(await asyncio.to_thread(ctx.modules.run_checks, copy, ctx.facts), "check")


def _sheets(ctx: Context, **more: object) -> dict:
    return supported(ctx.modules.verify, cache=ctx.cache(), shared=user_cache(), **more)


async def prove(ctx: Context, design: Design, claims: list[Finding]) -> list[Finding]:
    """The claims with the proof that their own quotes give. No model is asked."""
    return await ctx.modules.verify(design, ctx.facts, claims, None, **_sheets(ctx))


async def answer_on(
    ctx: Context, design: Design, finding: Finding, *, changed: bool = True
) -> Finding:
    """The verifier's answer. With `changed`, the design was edited since the claim was made."""
    claim = finding.model_copy(
        update={"status": FindingStatus.open, "fix": None, "verdict": ""}, deep=True
    )
    ctx.worker.take_failures()
    options = _sheets(ctx, changed=changed)
    answers = await ctx.modules.verify(design, ctx.facts, [claim], ctx.worker, **options)
    # A verifier that swallowed a failed call has not cleared anything.
    if ctx.worker.refused:
        raise BudgetExceeded(ctx.worker.message())
    if failures := ctx.worker.take_failures():
        raise WorkerError("verification failed: " + "; ".join(failures.values()))
    answers = [f for f in answers if f.id == finding.id or same(f, finding)]
    if silent := next((f for f in answers if ctx.modules.is_unverified(f)), None):
        raise WorkerError(f"the verifier gave no answer, so nothing is proven: {silent.verdict}")
    if not answers:
        raise WorkerError("the verifier gave no answer, so nothing is proven")
    return next((f for f in answers if f.status != FindingStatus.dismissed), answers[0])


async def still_claimed(ctx: Context, design: Design, finding: Finding) -> Finding | None:
    """The verifier's answer if it still stands on this design, or None if it was refuted."""
    answer = await answer_on(ctx, design, finding)
    return None if answer.status == FindingStatus.dismissed else answer


def unconfirmed(answer: Finding) -> str | None:
    """Why this answer of the verifier does not confirm the claim, or None if it does."""
    if answer.status == FindingStatus.dismissed:
        return f"the verifier refuted the claim: {answer.verdict}"
    if proven_by(answer) != "datasheet":
        return f"the verifier did not confirm the claim with a quote: {answer.verdict}"
    return None


def answer_text(claim: Finding) -> str:
    return claim.verdict or claim.detail.rpartition("\n\nVerifier: ")[2]


def add_new(ctx: Context, after: list[Finding]) -> list[Finding]:
    """List check findings that are new, are back after a repair, or got more severe."""
    known = [f for f in ctx.run.findings if f.origin == "check"]
    fresh, back = [], []
    for f in after:
        old = find(f, known)
        if old is None:
            fresh.append(f)
        elif old.status == FindingStatus.fixed or RANK[f.severity] > RANK[old.severity]:
            back.append(f.model_copy(update={"id": old.id, "fix": f.fix or old.fix}))
    fresh = normalise(fresh, "check", (f.id for f in ctx.run.findings))
    return [ctx.put(f) for f in back + fresh]
