from __future__ import annotations

import logging

from ..checks.names import is_ground
from ..checks.spacing import net_gaps
from ..models import Candidate, Design, Finding, Machine, Model, Severity
from . import copper
from .ampacity import route_wide, thin_copper, unsure_copper, widths_for
from .edge import body, centred, fit, nearest_pad, slide
from .errors import finding
from .gaps import CONTACT_GAPS, contact_distance, crowded, own_gaps, with_volts
from .labels import label, under_parts
from .plan import Plan, load_contacts
from .planes import add_planes, set_planes, split_planes
from .pour import pour
from .schemas import Idea
from .score import measure, score, unpublished
from .tabs import Tab, shares, tab_findings
from .toolkit import Toolkit, Variant, edge_room, facing_edges, realise, with_pads
from .wishes import measured

log = logging.getLogger(__name__)

ROUTE_SECONDS = 30
# Finding wire links takes longer, and a busy machine must not make a board look impossible.
ONE_LAYER_SECONDS = 120
# The router works on a grid.
GAP_SLACK = 0.01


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
    contacts = load_contacts(plan)
    if not contacts:
        return _one(plan, ideas, machine, toolkit, job)
    widest = CONTACT_GAPS[0]

    def tried(place: float, gap: float) -> Candidate:
        now = job.model_copy(update={"variant": job.variant.model_copy(update={"contact_gap": place})})
        return _one(plan, ideas, machine, toolkit, now, contacts, gap)

    best = tried(0, widest)
    if not best.legal and best.step != "place":
        best = tried(0, 0)
    # What fails without the room too costs no more tries.
    if not best.legal:
        return best
    # More room between the parts first, then less room around the contacts.
    for place, gap in ((widest, widest), *((0, g) for g in CONTACT_GAPS[1:])):
        if best.metrics["contact_gap"] >= gap - GAP_SLACK:
            break
        done = tried(place, gap)
        if done.legal and done.metrics["contact_gap"] > best.metrics["contact_gap"]:
            best = done
    return best


def _one(
    plan: Plan, ideas: list[Idea], machine: Machine, toolkit: Toolkit, job: Job,
    contacts: dict[str, set[str]] | None = None, gap: float = 0,
) -> Candidate:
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
        return _evaluate(plan, idea, machine, toolkit, job, done, contacts or {}, gap)
    except Exception as e:
        log.exception("candidate %s failed", job.id)
        done.legal, done.score = False, None
        done.lost_because = "An internal error stopped this candidate"
        done.findings.append(
            finding("author.crash", f"Building this candidate stopped: {type(e).__name__}", str(e))
        )
        return done


def _evaluate(
    plan: Plan, idea: Idea, machine: Machine, toolkit: Toolkit, job: Job, done: Candidate,
    contacts: dict[str, set[str]], gap: float,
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
    hugs = plan.outline.shape == "fit"
    facing = facing_edges(plan, idea, job.variant, machine) if hugs else {}
    if hugs:
        solved = slide(solved, facing, plan.outline.margin)
    placed = realise(plan, solved)
    if not hugs:
        tied = {s for r in idea.rules if r.kind in ("edge", "corner") for s in r.edge.split("-")}
        tied |= set(facing_edges(plan, idea, job.variant, machine).values())
        if any(r.kind == "fixed" for r in idea.rules):
            tied |= {"left", "top"}
        placed = with_pads(plan, centred(plan, placed, tied, edge_room(machine)))
    # Copper that is not connected yet is normal before routing; anything else is not.
    early = [f for f in errors_in(toolkit.machine_check(placed, machine))]
    if early:
        done.design, done.findings = placed, early
        return _lost(done, known)
    done.step = "route"

    limits = machine
    if hugs:
        # Tracks keep the margin too, unless a pad already sits nearer to the edge.
        near = min(plan.outline.margin, nearest_pad(placed))
        limits = machine.model_copy(update={"edge_clearance": max(edge_room(machine), near)})
    options: dict = {"seed": job.variant.seed, "timeout": ROUTE_SECONDS}
    gaps = own_gaps(plan, machine, toolkit.find_gaps)
    room = {n: gap for nets in contacts.values() for n in nets if gap}
    apart = with_volts(placed, gaps, room)
    if apart:
        options["own_gaps"] = apart
    joined: set[str] = set()
    if machine.max_layers == 1:
        covered = [body(plan.part(p.ref), p.placement) for p in placed.parts]
        options |= {"jumpers": True, "timeout": ONE_LAYER_SECONDS, "bodies": covered}
    if machine.max_layers >= 4:
        placed, joined = add_planes(plan, placed, limits, widths_for(plan, machine))
    routed, narrow = _routed(plan, placed, limits, toolkit, joined, options)
    if not routed.complete and apart != gaps:
        # A finished board with a finding about its gaps says more than an unfinished one.
        options["own_gaps"] = gaps
        routed, narrow = _routed(plan, placed, limits, toolkit, joined, options)
    design = routed.design
    if hugs:
        fixed = any(r.kind == "fixed" for r in idea.rules)
        design = fit(plan, design, facing, edge_room(machine), ("left", "top") if fixed else ())
    if machine.max_layers >= 4:
        apart = set_planes(design, machine)
        weak = {x.net for f in thin_copper(plan, apart, machine, toolkit) for x in f.locations}
        design = set_planes(design, machine, weak) if weak else apart
    done.design = design
    # Nobody asked for the room around contacts, so only what is left of it matters.
    unasked = room.keys() - net_gaps(design).keys()
    found = [
        # The planes are filled at the end, so tracks that cut them now mean nothing.
        *(f for f in routed.findings if f.rule != "route.refill" and not _is_room(f, unasked)),
        *split_planes(design, machine),
        *under_parts(plan, design),
        *(f for f in narrow if not _is_room(f, unasked)),
        *judge(plan, design, machine, toolkit),
        *toolkit.circuit_check(design, plan.facts),
    ]
    if not routed.complete and not errors_in(found):
        found.append(finding("author.unrouted", "The router did not finish this board"))
    done.findings = _unique(known + found)
    done.metrics = measure(plan, design, machine, toolkit)
    done.metrics["unrouted"] = len(routed.unrouted)
    if tight := sum(f.rule == "voltage-spacing" for f in found):
        done.metrics["voltage_gaps"] = tight
    if contacts:
        done.metrics["contact_gap"] = contact_distance(design, contacts, toolkit.pairs)
    done.unrouted = list(routed.unrouted)
    if routed.complete:
        done.step = "check"
    done.legal = not errors_in(done.findings)
    if not done.legal:
        return _lost(done, [])
    design, tabs = _poured(plan, design, machine, toolkit)
    if (share := shares(tabs)) is not None:
        done.metrics["tab_copper"] = share
    done.findings += tab_findings(tabs) + thin_copper(plan, design, machine, toolkit)
    if errors_in(done.findings):
        done.design, done.legal = design, False
        return _lost(done, [])
    if plan.pours == "wanted" and not any(is_ground(z.net or "") for z in design.board.zones):
        done.findings.append(
            finding(
                "author.unmet-demand", "The ground area asked for was left out",
                "A pad would hang on one thermal spoke, or the area would join nothing.",
                Severity.warning, key="pour",
            )
        )  # fmt: skip
    done.findings = [*unsure_copper(plan, design, machine, toolkit), *done.findings]
    done.score, done.step = score(plan, done.metrics), "done"
    done.design, hidden, lost = label(plan, design, machine, toolkit.silkscreen(design))
    if hidden:
        done.findings.append(
            finding(
                "author.hidden-label", f"No room for the reference text of {', '.join(hidden)}",
                "The text is hidden on the board.", Severity.info,
            )
        )  # fmt: skip
    if lost:
        text = "; ".join(f"{ref} pin {', '.join(names)}" for ref, names in sorted(lost.items()))
        done.findings.append(
            finding(
                "author.pin-names", f"No room to print the pin names of {', '.join(sorted(lost))}",
                f"Not on the board: {text}. Look them up before you connect a wire.",
                Severity.warning, locations=[{"ref": r} for r in sorted(lost)],
            )
        )  # fmt: skip
    done.findings += measured(plan, done.design)
    return done


def _is_room(found: Finding, nets: set[str]) -> bool:
    return found.rule == "route.close" and any(x.net in nets for x in found.locations)


def _routed(plan: Plan, placed: Design, limits: Machine, toolkit: Toolkit, joined: set[str], options: dict):
    """The routed board, and the strong nets that did not get their width."""
    placed, narrow = route_wide(plan, placed, limits, toolkit, joined, **options)
    if joined:
        options = options | {"nets": [n for n in plan.nets if n not in joined]}
    return toolkit.route(placed, limits, **options), narrow


def judge(plan: Plan, design: Design, machine: Machine, toolkit: Toolkit) -> list[Finding]:
    """What every check says about the copper of a routed board."""
    linked = {n for p in design.parts if p.value == copper.WIRE_LINK for n in (p.pins[0].net,)}
    return [
        *copper.compare(plan, design, toolkit.pairs),
        *copper.wrong_layers(design, machine),
        *crowded(design, own_gaps(plan, machine, toolkit.find_gaps), toolkit.pairs),
        # The field sees no wires; `compare` proves that the links join these nets.
        *(
            f for f in toolkit.field_check(design, machine)
            if f.rule != "frep_unconnected" or not linked & {x.net for x in f.locations}
        ),
        *toolkit.machine_check(design, machine),
    ]


def _poured(
    plan: Plan, design: Design, machine: Machine, toolkit: Toolkit
) -> tuple[Design, list[Tab]]:
    """The board with copper areas, or as it was if their vias would break a rule."""
    filled, tabs = pour(plan, design, machine)
    if filled is design:
        return design, tabs
    if errors_in(judge(plan, filled, machine, toolkit)):
        return design, [t.model_copy(update={"copper": t.pad}) for t in tabs]
    return filled, tabs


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
