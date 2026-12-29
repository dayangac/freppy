from __future__ import annotations

import asyncio
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..interfaces import Worker, WorkerError
from ..models import Design, Finding, FindingStatus, PartFacts
from . import evidence, prompts
from .computed import Workings
from .core import context, places
from .slices import clean
from .worker import ask

log = logging.getLogger(__name__)

NOT_RUN = "Not checked: the model call failed."
QUOTED = (
    "The verifier was not asked. The review quotes {where}. "
    "Nobody has checked whether the quote supports the claim."
)
ALONE = "The verifier was not asked, and no quote proves the claim: only the review says so."
UNPROVEN = "Only the first reading says so. Nothing at hand can prove or refute it."
# A less certain refutation leaves the claim open, since a lost true claim costs a board.
REFUTE = 0.7
MAX_GROUP = 6


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerifyReply(_Reply):
    reason: str = Field(max_length=2000)
    verdict: Literal["refuted", "confirmed", "unsure", "not_checkable"]
    confidence: float = Field(ge=0, le=1)
    quotes: list[evidence.Quote] = Field(default=[], max_length=8)


class Answer(VerifyReply):
    claim: int


class GroupReply(_Reply):
    answers: list[Answer] = Field(max_length=MAX_GROUP)


@dataclass
class Case:
    """A claim with what code can hand the verifier beyond what the first reading was shown."""

    finding: Finding
    pages: list[evidence.Page] = field(default_factory=list)
    workings: list[str] = field(default_factory=list)


def is_unverified(finding: Finding) -> bool:
    """True if verify() tried to check this finding and the call failed. A claim that was not sent
    for lack of evidence is no such failure: it is open with `proof` "model"."""
    return finding.verdict.startswith(NOT_RUN)


def _is_claim(finding: Finding) -> bool:
    return (
        finding.origin == "review" and finding.status == FindingStatus.open and not finding.is_gap
    )


def build_cases(
    design: Design, facts: dict[str, PartFacts], claims: list[Finding], sheets: evidence.Sheets
) -> list[Case]:
    workings = Workings(design, facts)
    return [Case(f, evidence.pages_for(design, facts, f, sheets), workings.of(f)) for f in claims]


def group(cases: list[Case]) -> list[list[Case]]:
    """Claims about one part share a call: the part with the datasheet, or else the first one."""
    groups: dict[str, list[Case]] = {}
    for case in cases:
        refs = [p.ref for p in case.pages] + [x.ref or x.net or "" for x in case.finding.locations]
        groups.setdefault(refs[0] if refs else "", []).append(case)
    return [g[i : i + MAX_GROUP] for g in groups.values() for i in range(0, len(g), MAX_GROUP)]


def _claim_text(number: int, case: Case) -> str:
    f = case.finding
    given = "\n".join(
        f"{c.source}{f' p.{c.page}' if c.page else ''}: {clean(c.quote, 300)}" for c in f.evidence
    )
    return prompts.CLAIM.format(
        number=number,
        title=clean(f.title, 200),
        claim=prompts.data(f.detail, "claim"),
        locations=places(f),
        evidence=prompts.data(given, "evidence"),
    )


def build_prompt(
    design: Design,
    facts: dict[str, PartFacts],
    cases: list[Case],
    sheets: evidence.Sheets,
    changed: bool,
) -> str:
    findings = [c.finding for c in cases]
    slice_text, facts_text = context(design, facts, findings)
    worked = "\n".join(dict.fromkeys(line for c in cases for line in c.workings))
    return prompts.VERIFY_TASK.format(
        claims="\n\n".join(_claim_text(i, c) for i, c in enumerate(cases, 1)),
        changed=prompts.CHANGED if changed else "",
        design=slice_text,
        facts=facts_text,
        workings=prompts.WORKINGS.format(lines=prompts.data(worked, "design")) if worked else "",
        pages=evidence.render_pages(design, findings, [c.pages for c in cases], sheets),
        each=prompts.EACH if len(cases) > 1 else "",
    )


async def verify(
    design: Design,
    facts: dict[str, PartFacts],
    findings: list[Finding],
    worker: Worker | None,
    *,
    cache: Path | None = None,
    shared: Path | None = None,
    changed: bool = False,
) -> list[Finding]:
    """Try to refute each open model finding for which code has evidence that the first reading was
    not shown. The others stay open with `proof` "model" at no cost. Returns every input once, in
    order. Refuted ones are `dismissed`, failed calls satisfy `is_unverified`, and other origins
    are unchanged. `proof` becomes "datasheet" only for a confirmed claim with a quote that code
    found again. Without `cache`, only datasheets next to the design are at hand. `changed` says
    that the design was edited after the claims were made, so all of them are sent. Without a
    `worker` no model is asked, and a claim gets "datasheet" if a quote of its own holds."""
    claims = [f for f in findings if _is_claim(f)]
    with tempfile.TemporaryDirectory(prefix="review-") as tmp:
        sheets = await evidence.load(design, facts, claims, cache or Path(tmp), shared)
    if worker is None:
        own = {id(f): _by_own_quotes(design, facts, f, sheets) for f in claims}
        return [own.get(id(f), f) for f in findings]
    cases = build_cases(design, facts, claims, sheets)
    sent = [c for c in cases if changed or c.pages or c.workings]
    judged = {id(c.finding): _unproven(design, c.finding, sheets) for c in cases}
    log.info("%d of %d claims have evidence to check them with", len(sent), len(cases))

    async def ask_about(some: list[Case]) -> None:
        prompt = build_prompt(design, facts, some, sheets, changed)
        label = f"verify:{some[0].finding.id}"
        try:
            if len(some) == 1:
                answers = {
                    1: await ask(worker, prompt, VerifyReply, system=prompts.VERIFY, label=label)
                }
            else:
                reply = await ask(worker, prompt, GroupReply, system=prompts.VERIFY, label=label)
                answers = {a.claim: a for a in reply.answers}
            problem = "no answer for this claim"
        except WorkerError as e:
            log.warning("could not verify %s: %s", ", ".join(c.finding.id for c in some), e)
            answers, problem = {}, str(e)
        for number, case in enumerate(some, 1):
            found = answers.get(number)
            judged[id(case.finding)] = (
                _judge(design, facts, case.finding, found, sheets)
                if found
                else _failed(case.finding, problem)
            )

    await asyncio.gather(*(ask_about(some) for some in group(sent)))
    return [judged.get(id(f), f) for f in findings]


def _fresh(finding: Finding) -> Finding:
    result = finding.model_copy(update={"verdict": ""}, deep=True)
    if result.proof != "code":
        result.proof = "model"
    return result


def _failed(finding: Finding, problem: str) -> Finding:
    result = _fresh(finding)
    result.confidence = min(finding.confidence, 0.4)
    result.verdict = f"{NOT_RUN} {problem}"
    return result


def _to_settle(design: Design, finding: Finding, sheets: evidence.Sheets) -> str:
    files = evidence.files_to_add(design, finding, sheets)
    return f"\nTo settle it, add {' and '.join(files)} next to the design." if files else ""


def _unproven(design: Design, finding: Finding, sheets: evidence.Sheets) -> Finding:
    result = _fresh(finding)
    if result.proof != "code":
        result.verdict = UNPROVEN + _to_settle(design, finding, sheets)
    return result


def _by_own_quotes(
    design: Design, facts: dict[str, PartFacts], finding: Finding, sheets: evidence.Sheets
) -> Finding:
    result = _fresh(finding)
    if result.proof == "code":
        return result
    kept, reasons = [], []
    for cite in finding.evidence:
        if cite.page is None or not cite.quote:
            continue
        name = Path(cite.source).name
        # Two chips of one kind share a datasheet.
        refs = [r for r, (source, _) in sheets.pages.items() if Path(source).name == name]
        dropped = []
        for ref in refs or [name]:
            quote = evidence.Quote(file=ref, page=cite.page, text=cite.quote)
            held, dropped = evidence.check_quotes(design, facts, finding, [quote], sheets)
            if held:
                kept.append(cite)
                break
        else:
            reasons += dropped
    if kept:
        where = f"{clean(Path(kept[0].source).name, 80)} p. {kept[0].page}"
        result.proof = "datasheet"
        result.evidence = kept + [c for c in result.evidence if c not in kept]
        result.verdict = QUOTED.format(where=where)
    else:
        result.verdict = "\n".join([ALONE, *reasons]) + _to_settle(design, finding, sheets)
    return result


def _judge(
    design: Design,
    facts: dict[str, PartFacts],
    finding: Finding,
    reply: VerifyReply,
    sheets: evidence.Sheets,
) -> Finding:
    result = _fresh(finding)
    cites, dropped = evidence.check_quotes(design, facts, finding, reply.quotes, sheets)
    result.verdict = "\n".join([reply.reason.strip(), *dropped])
    log.info("%s %s (%.2f): %s", finding.id, reply.verdict, reply.confidence, finding.title)
    if reply.verdict == "refuted" and reply.confidence >= REFUTE:
        result.status = FindingStatus.dismissed
        result.confidence = min(finding.confidence, 1 - reply.confidence)
    elif reply.verdict == "confirmed":
        result.confidence = reply.confidence
        if cites and result.proof != "code":
            result.proof = "datasheet"
        result.evidence += [c for c in cites if c not in result.evidence]
    else:
        result.confidence = min(finding.confidence, reply.confidence, 0.5)
    if reply.verdict == "not_checkable":
        result.verdict += _to_settle(design, finding, sheets)
    return result
