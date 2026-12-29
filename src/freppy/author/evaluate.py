from __future__ import annotations

import logging

from ..models import Candidate, Design, Finding, Machine, Model, Severity
from . import copper
from .errors import finding
from .labels import label
from .plan import Plan
from .pour import pour
from .schemas import Idea
from .score import measure, score, unpublished
from .toolkit import Toolkit, Variant, realise

log = logging.getLogger(__name__)

ROUTE_SECONDS = 30


class Job(Model):
    id: str
    parent: str | None = None
    generation: int = 0
    variant: Variant


def errors_in(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == Severity.error]


def _unique(findings: list[Finding]) -> list[Finding]:
    return list({f.id: f for f in findings}.values())


def evaluate(
    plan: Plan, ideas: list[Idea], machine: Machine, toolkit: Toolkit, job: Job
) -> Candidate:
    """Place, route and check one variant. Never raises: a crash is an illegal candidate."""
    idea = ideas[job.variant.idea]
    done = Candidate(id=job.id, parent=job.parent, note=idea.name)
    if missing := unpublished(machine):
        text = f"{machine.name} does not publish: {', '.join(missing)}"
        done.note += f". Not judged or scored, {text}"
        done.findings.append(
            finding(
                "author.unpublished-limit", text, "These limits were not checked.",
                Severity.info, is_gap=True,
            )
        )  # fmt: skip
    try:
        return _evaluate(plan, idea, machine, toolkit, job, done)
    except Exception as e:
        log.exception("candidate %s failed", job.id)
        done.legal, done.score = False, None
        done.lost_because = "An internal error stopped this candidate"
        done.findings.append(
            finding("author.crash", f"Building this candidate stopped: {type(e).__name__}", str(e))
        )
        return done


def _evaluate(
    plan: Plan, idea: Idea, machine: Machine, toolkit: Toolkit, job: Job, done: Candidate
) -> Candidate:
    known = list(done.findings)
    program = toolkit.make_program(plan, idea, job.variant, machine)
    done.step = "place"
    try:
        solved = toolkit.solve(program)
    except Exception as e:
        result = getattr(e, "result", None)
        if result is None:
            raise
        done.metrics["placement_off_mm"] = round(sum(v.amount for v in result.violations), 4)
        done.findings = [
            finding("author.placement", v.message, result.note, key=f"{v.kind}-{n}")
            for n, v in enumerate(result.violations[:20])
        ] or [finding("author.placement", "No legal placement", str(e))]
        done.design = realise(plan, result.design)
        return _lost(done, known)
    placed = realise(plan, solved)
    # Copper that is not connected yet is normal before routing; anything else is not.
    early = [f for f in errors_in(toolkit.machine_check(placed, machine))]
    if early:
        done.design, done.findings = placed, early
        return _lost(done, known)
    done.step = "route"

    routed = toolkit.route(placed, machine, seed=job.variant.seed, timeout=ROUTE_SECONDS)
    design = routed.design
    done.design = design
    found = [
        *routed.findings,
        *copper.compare(plan, design, toolkit.pairs),
        *toolkit.field_check(design, machine),
        *toolkit.machine_check(design, machine),
        *toolkit.circuit_check(design, plan.facts),
    ]
    if not routed.complete and not errors_in(found):
        found.append(finding("author.unrouted", "The router did not finish this board"))
    done.findings = _unique(known + found)
    done.metrics = measure(plan, design, machine, toolkit)
    done.metrics["unrouted"] = len(routed.unrouted)
    done.unrouted = list(routed.unrouted)
    if routed.complete:
        done.step = "check"
    done.legal = not errors_in(done.findings)
    if not done.legal:
        return _lost(done, [])
    done.score, done.step = score(plan, done.metrics), "done"
    design = _poured(plan, design, machine, toolkit)
    done.design, hidden = label(plan, design, machine)
    if hidden:
        done.findings.append(
            finding(
                "author.hidden-label", f"No room for the reference text of {', '.join(hidden)}",
                "The text is hidden on the board.", Severity.info,
            )
        )  # fmt: skip
    return done


def _poured(plan: Plan, design: Design, machine: Machine, toolkit: Toolkit) -> Design:
    """The board with ground areas, or as it was if their vias would break a rule."""
    filled = pour(plan, design, machine)
    if filled is design:
        return design
    faults = [
        *copper.compare(plan, filled, toolkit.pairs),
        *toolkit.field_check(filled, machine),
        *toolkit.machine_check(filled, machine),
    ]
    return design if errors_in(faults) else filled


def _lost(done: Candidate, known: list[Finding]) -> Candidate:
    done.findings = _unique(known + done.findings)
    faults = errors_in(done.findings)
    done.lost_because = {
        "place": "No legal placement",
        "route": "Not fully routed",
        "check": "Failed a check",
    }[done.step] + f": {faults[0].title}"
    return done


def fitness(candidate: Candidate) -> tuple[float, ...]:
    """Order for the search only. Any legal candidate beats every illegal one."""
    if candidate.legal:
        return (2, candidate.score or 0)
    if "unrouted" in candidate.metrics:
        return (1, -candidate.metrics["unrouted"], -len(errors_in(candidate.findings)))
    return (0, -candidate.metrics.get("placement_off_mm", 1e9), 0)
