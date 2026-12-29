from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from typing import Any

from ...author.caller import Caller
from ...author.circuit import read_spec
from ...author.errors import AuthorStop
from ...author.schemas import SpecReply
from ...author.toolkit import Toolkit
from ...engine.cache import user_cache
from ...engine.store import new_run_id
from ...interfaces import Worker
from ...models import BuildConfig, Machine, Usage
from . import cost, hazards, library
from .model import (
    MAX_QUESTIONS,
    BoardPlan,
    Connector,
    Estimate,
    Figure,
    PlannedBoard,
    PlannedPart,
    PlanReply,
    Question,
    Supply,
    Warning,
)
from .numbers import amounts, plain, said, times

MAX_SPEC = 8000
# A plan that needs more than this is not worth waiting for.
MAX_PLAN_USD = 0.25
PLAN_TRIES = 2

EXTRA = """

The user reads this answer as a plan and approves it before anything is built, so also give:
- purpose, supplies, connectors and not_covered, in plain words for a beginner.
- supplies: each voltage that brings power to the board, leaves it for a load or is made on it. No \
signal levels. amps: the highest \
continuous current with all loads together, worked out if the description gives the parts of it. \
quote: copy the words of the description that state the numbers, or leave it empty.
- questions: at most 3, each with the answer that your parts list already follows. Ask only if \
another answer would change the board, and never what the description already says.
- Keep each requirement, assumption and placement under 20 words, and leave out assumptions that a \
reader would take for granted. Say each thing once: what stands in not_covered is no assumption.
- A pitch or size that you name in any text also stands in `dimensions` of its part."""


class PlanCaller(Caller):
    """Asks for the author's first step and the plan in one answer, so that it is paid once."""

    def __init__(self, worker: Worker, more: str, **options: Any) -> None:
        super().__init__(worker, lambda *_, **__: None, **options)
        self._more = more

    async def ask(self, step, prompt, reply, check=lambda _: [], **more):
        return await super().ask(step, prompt + EXTRA + self._more, PlanReply, check, **more)


async def make_plan(
    description: str,
    config: BuildConfig,
    machine: Machine,
    worker: Worker,
    *,
    rows: list[dict[str, Any]] | None = None,
    left: float | None = None,
    toolkit: Toolkit | None = None,
    stop: Callable[[], bool] = lambda: False,
    spent: Usage | None = None,
) -> BoardPlan:
    """One model call, then everything that code can say about its answer.

    Raises ValueError or AuthorStop. `spent` gets the usage even then.
    """
    description = description.strip()
    if not description:
        raise ValueError("the description is empty")
    if len(description) > MAX_SPEC:
        raise ValueError(f"the description is over {MAX_SPEC} characters")
    began = time.monotonic()
    caller = PlanCaller(
        worker, hazards.told_to_model(description), max_calls=PLAN_TRIES + 1,
        max_cost_usd=min(MAX_PLAN_USD, left) if left is not None else MAX_PLAN_USD,
        tries=PLAN_TRIES, stop=stop,
    )  # fmt: skip
    if spent is not None:
        caller.usage = spent
    reply = await read_spec(caller, description, machine, open_layers=not config.layers)
    usage, refs = caller.usage, {p.ref for p in reply.parts}
    plan = BoardPlan(
        id=new_run_id(), created=time.time(), description=description, machine=config.machine,
        model=config.model, worker=config.worker, layouts=config.candidates, title=reply.title,
        purpose=reply.purpose, impossible=reply.impossible,
        supplies=[_supply(n, s, description, refs) for n, s in enumerate(reply.supplies, 1)],
        parts=[
            PlannedPart(ref=p.ref, role=p.role, value=p.value,
                        basis="said" if _named(p.value, description) else "assumed")
            for p in reply.parts
        ],
        connectors=_connectors(reply, description),
        board=_board(reply, description, config, machine),
        assumptions=reply.assumptions, not_covered=reply.not_covered[:6],
        estimate=_priced(reply, config, rows or [], left, usage),
        usage=usage.model_copy(),
        spec=reply.model_dump(mode="json", include=set(SpecReply.model_fields) - {"questions"}),
    )  # fmt: skip
    missing = {}
    if not plan.impossible:
        missing = await asyncio.to_thread(_look_up, plan, reply, machine, toolkit or Toolkit())
    _ask(plan, reply, missing)
    judge(plan)
    plan.seconds = round(time.monotonic() - began, 1)
    return plan


def judge(plan: BoardPlan) -> BoardPlan:
    """Work the warnings out anew, as after each change by the user."""
    plan.warnings = [Warning(kind=k, text=t) for k, t in hazards.warnings(plan)]
    asked = {q.about for q in plan.questions}
    plan.warnings += [
        Warning(kind=f"part:{p.ref}", text=p.missing)
        for p in plan.parts if p.missing and f"part:{p.ref}" not in asked
    ]  # fmt: skip
    return plan


def _priced(
    reply: PlanReply, config: BuildConfig, rows: list, left: float | None, usage: Usage
) -> Estimate:
    rest = None if left is None else max(left - usage.cost_usd, 0.05)
    return cost.estimate(len(reply.parts), config, rows, left=rest, unpriced=bool(usage.unpriced))


def _supply(number: int, s: Any, description: str, refs: set[str]) -> Supply:
    def figure(value: float | None, unit: str) -> Figure:
        quote = s.quote.strip()[:200]
        if said(value, unit, quote, description):
            return Figure(value=value, basis="said", cite=quote)
        if unit == "A" and (n := times(value, quote, description)):
            return Figure(value=value, basis="said", cite=f"{n} x {quote}")
        # A current needs the right words around it; a voltage that is named at all is this one.
        if unit == "V" and value and any(abs(a - value) < 1e-6 for a in amounts(description, unit)):
            return Figure(value=value, basis="said")
        return Figure(value=value)

    return Supply(
        id=f"s{number}", name=s.name, at=[r for r in s.at if r in refs], flow=s.flow, volts=figure(s.volts, "V"),
        amps=figure(s.amps, "A"),
    )  # fmt: skip


def _named(value: str, description: str) -> bool:
    words = plain(description).replace("-", "").split()
    names = [n.replace("-", "").lower() for n in library._part_numbers(value)]
    return any(n.startswith(w) or w.startswith(n) for n in names for w in words if len(w) >= 5)


def _connectors(reply: PlanReply, description: str) -> list[Connector]:
    roles = {p.ref: p.role for p in reply.parts}
    found = []
    for c in reply.connectors:
        if c.ref not in roles:
            continue
        side = c.edge != "any" and re.search(rf"\b{c.edge}\b", description, re.IGNORECASE)
        found.append(
            Connector(
                ref=c.ref, role=roles[c.ref], carries=c.carries,
                edge=c.edge if side else "any", basis="said" if side else "assumed",
            )
        )  # fmt: skip
    return found


def _board(reply: PlanReply, description: str, config: BuildConfig, machine: Machine) -> PlannedBoard:
    named = reply.layers if re.search(r"\blayer|\bsided\b", description, re.IGNORECASE) else 0
    layers = config.layers or named or min(2, machine.max_layers)
    return PlannedBoard(
        width=reply.width, height=reply.height, size_is=reply.size_is, round=reply.round,
        size_basis="said" if reply.width or config.outline else "assumed",
        layers=layers, layers_basis="said" if config.layers or named else "assumed",
        outline=config.outline,
    )  # fmt: skip


def _look_up(plan: BoardPlan, reply: PlanReply, machine: Machine, toolkit: Any) -> dict:
    facts = library.known_facts(user_cache())
    missing = {}
    for part, need in zip(plan.parts, reply.parts, strict=True):
        if found := library.supply_range(part.value, facts):
            part.range, part.range_text = found
        try:
            part.missing, near = library.look_up(toolkit, machine, need)
        except (OSError, ValueError):
            continue
        if part.missing:
            missing[part.ref] = near
    return missing


def _ask(plan: BoardPlan, reply: PlanReply, missing: dict[str, dict[str, str]]) -> None:
    """The three questions that matter most; what is left out is shown as an assumption."""
    found = []
    for part in plan.parts:
        near = missing.get(part.ref)
        if near:
            found.append(
                Question(
                    id=f"part-{part.ref}", about=f"part:{part.ref}",
                    text=f"{part.missing} What takes its place ({part.role})?",
                    proposal=f"{near['value']}, with the same pins",
                    options=[f"Another part that does the job of {part.value}"],
                    changes="The part and its place on the board", swap=near,
                )
            )  # fmt: skip
    found = [*hazards.asks(hazards.words_of(plan)), *found]
    if q := hazards.current_question(plan.supplies):
        found.append(q)
    for n, a in enumerate(reply.questions, 1):
        # An answer that changes nothing on the board is not worth a question.
        if a.changes.strip() and a.proposal.strip() and a.question.strip():
            found.append(
                Question(id=f"q{n}", text=a.question, proposal=a.proposal, options=a.others,
                         changes=a.changes)
            )  # fmt: skip
    plan.questions = found[:MAX_QUESTIONS]
    plan.assumptions = [*plan.assumptions, *(f"{q.text} {q.proposal.rstrip('.')}." for q in found[MAX_QUESTIONS:])]


__all__ = ["AuthorStop", "judge", "make_plan"]
