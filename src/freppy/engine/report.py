from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..models import (
    Cite,
    Design,
    EditOp,
    Finding,
    FindingStatus,
    Location,
    Run,
    RunConfig,
    RunStatus,
    Severity,
    StageName,
    WorkerChoice,
)
from .changes import changes
from .fills import swap
from .findings import AGREED, UNRESOLVED, dismissal_key, faults, only_model, tally, unresolved
from .layout import EXPORTED, pending
from .repair import Outcome, RepairResult
from .store import State

HEADLINE = {
    RunStatus.passed: "PASSED",
    RunStatus.failed: "FINDINGS REMAIN",
    RunStatus.error: "INCOMPLETE, NOT A PASS",
    RunStatus.cancelled: "CANCELLED, NOT A PASS",
}
TOP_NOTES = 8
STAGE_WORD = {
    RunStatus.passed: "completed",
    RunStatus.error: "**did not complete**",
    RunStatus.cancelled: "**cancelled**",
    RunStatus.skipped: "**not run**",
}


def esc(text: Any, limit: int = 2000) -> str:
    """Design files, datasheets and model replies are untrusted, so no markup survives."""
    flat = re.sub(r"\s+", " ", str(text)).strip()
    if len(flat) > limit:
        flat = flat[: limit - 3] + "..."
    flat = flat.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_\[\]|#~!])", r"\\\1", flat)


def where(loc: Location) -> str:
    text = loc.ref or ""
    if loc.pin:
        text += f" pin {loc.pin}"
    if loc.net:
        text += f"{' on ' if text else ''}net {loc.net}"
    if loc.x is not None and loc.y is not None:
        text += f"{' ' if text else ''}at ({loc.x:g}, {loc.y:g}) mm"
    return text


def cite(c: Cite) -> str:
    page = f", p. {c.page}" if c.page is not None else ""
    quote = f': "{esc(c.quote, 400)}"' if c.quote else ""
    return f"{esc(c.source, 300)}{page}{quote}"


def step(edit: EditOp, old: str | None = None, fmt: Callable[[Any], str] = esc) -> str:
    """One edit, phrased as an instruction for a person in a CAD tool."""
    ref, was = fmt(edit.ref), f" (was {fmt(old)})" if old else ""
    if edit.op == "connect":
        return f"Connect {ref} pin {fmt(edit.pin)} to net {fmt(edit.net)}{was}"
    if edit.op == "disconnect":
        source = f" from net {fmt(old or edit.net)}" if old or edit.net else ""
        return f"Disconnect {ref} pin {fmt(edit.pin)}{source}"
    if edit.op == "set_value":
        return f"Set the value of {ref} to {fmt(edit.value)}{was}"
    if edit.op == "set_footprint":
        return f"Set the footprint of {ref} to {fmt(edit.footprint)}{was}"
    if edit.op == "remove_part":
        return f"Remove {ref}"
    part = edit.part
    if part is None:
        return f"Add {ref}"
    pins = ", ".join(f"pin {fmt(p.number)} to {fmt(p.net)}" for p in part.pins if p.net)
    details = " ".join(fmt(v) for v in (part.value, part.mpn, part.footprint) if v)
    return f"Add {ref} {details}".rstrip() + (f", with {pins}" if pins else "")


SOURCE = {
    "check": "code check",
    "review": "model review",
    "native": "native check",
    "external": "external tool",
}


DOUBT = "Only the model says so"


def doubt(group: list[Finding]) -> str:
    return f" ({DOUBT})" if only_model(group) else ""


def _label(f: Finding) -> str:
    text = f"`{f.id}` | {SOURCE[f.origin]}, rule {esc(f.rule)} | {f.status.replace('_', ' ')}"
    return f"{text} | {DOUBT}" if only_model([f]) else text


def _fault(group: list[Finding], state: State, undecided: dict[str, str]) -> list[str]:
    f, *others = group
    times = f" (x{len(group)})" if f.origin == "native" and others else ""
    out = [f"#### {esc(f.title, 300)}{times}", ""]
    out += [f"{_label(f)} | confidence {f.confidence:.0%}", "", esc(f.detail), ""]
    located = group if f.origin == "native" else [f]
    places = list(dict.fromkeys(where(loc) for g in located for loc in g.locations if where(loc)))
    if places:
        more = f" and {len(places) - 12} more" if len(places) > 12 else ""
        out.append(f"- Where: {esc('; '.join(places[:12]))}{more}")
    out += [f"- Evidence: {cite(c)}" for c in f.evidence]
    if f.origin == "native":
        named = [esc(t, 300) for t in dict.fromkeys(o.title for o in group) if t != f.title]
        if named:
            more = f" and {len(named) - 20} more" if len(named) > 20 else ""
            out.append(f"- Also: {'; '.join(named[:20])}{more}")
    else:
        out += [f"- Same fault: {_label(o)}: {esc(o.title, 300)}. {esc(o.detail)}" for o in others]
    if reason := state.dismissals.get(dismissal_key(f)):
        out.append(f"- Dismissed by the user: {esc(reason)}")
    elif f.status == FindingStatus.dismissed and f.origin == "check":
        out.append("- Withdrawn by the code checks, so it does not count as a fault")
    elif f.status == FindingStatus.dismissed:
        out.append("- Dismissed by the verifier, so it does not count as a fault")
    if f.verdict:
        out.append(f"- {'' if f.verdict == AGREED else 'Verifier: '}{esc(f.verdict)}")
    for one in group:
        if one.fix and one.status in UNRESOLVED:
            label = "Unverified proposal, do not rely on it"
            if one.id in undecided:
                label = f"Needs your decision: {undecided[one.id]}"
            elif one.status == FindingStatus.fix_failed:
                label = "Rejected repair, do not rely on it"
            edits = "; ".join(step(e) for e in one.fix.edits)
            out.append(f"- {label}: {esc(one.fix.summary)} ({edits})")
    return [*out, ""]


def _number(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def counts(run: Run) -> str:
    """The number of distinct faults, worded the same in the report and on the command line."""
    errors, warnings, fixed = tally(run.findings)
    text = f"{_number(errors, 'error')} and {_number(warnings, 'warning')} unresolved"
    return f"{text}, {fixed} repaired on a copy" if fixed else text


def _by_state(groups: list[list[Finding]]) -> str:
    states = [
        "unresolved" if g[0].status in UNRESOLVED else g[0].status.replace("_", " ") for g in groups
    ]
    return ", ".join(f"{states.count(s)} {s}" for s in dict.fromkeys(states))


def _summary(run: Run, groups: list[list[Finding]], undecided: dict[str, str]) -> list[str]:
    """What a reader must act on, before any detail."""
    left = [g for g in groups if g[0].status in UNRESOLVED and g[0].severity != Severity.info]
    errors = [g for g in left if g[0].severity == Severity.error]
    ours = [g for g in errors if g[0].origin != "native"]
    out = []
    if ours:
        out += ["**Can stop the board working:**", ""]
        for group in ours:
            note = " (needs your decision)" if any(f.id in undecided for f in group) else ""
            out.append(f"- {esc(group[0].title, 300)}{doubt(group)}{note}")
        out.append("")
    if native := [g for g in errors if g[0].origin == "native"]:
        out += ["**Native ERC/DRC errors:**", ""]
        out += [f"- {esc(g[0].title, 300)}{f' (x{len(g)})' if len(g) > 1 else ''}" for g in native]
        out.append("")
    fixed = [g for g in groups if g[0].status == FindingStatus.fixed and g[0].severity == "error"]
    if fixed:
        out += ["**Repaired on the copy, still present in your files:**", ""]
        out += [*(f"- {esc(g[0].title, 300)}" for g in fixed), ""]
    notes = sum(g[0].severity == Severity.info for g in groups)
    out.append(f"- Faults: {counts(run)}" + (f" (notes, not counted: {notes})" if notes else ""))
    return out


def _uncovered(state: State) -> list[str]:
    notes = state.facts_notes
    if not notes:
        return []
    out = ["", "**Not checked against a datasheet:**", ""]
    out += [f"- {esc(note, 1000)}" for note in notes[:TOP_NOTES]]
    if more := len(notes) - TOP_NOTES:
        out += [f'- and {more} more, listed under "What was not checked"'] if more > 0 else []
    return out


def bare_design(raw: dict) -> Design:
    return Design.model_validate(swap(raw, lambda filled: {}))


def parsed_board(outputs: dict) -> bool:
    return bool((outputs.get(StageName.ingest) or {}).get("board"))


def _not_checked(run: Run, outputs: dict, state: State, repair: RepairResult | None) -> list[str]:
    out = []
    for stage, status in run.stages.items():
        if status not in (RunStatus.passed, RunStatus.running, RunStatus.queued):
            out.append(
                f"Stage {stage} {STAGE_WORD.get(status, status)}: {esc(state.stage_notes.get(stage, status))}"
            )
    out += [f"{esc(f.title, 300)}: {esc(f.detail, 500)}" for f in run.findings if f.is_gap]
    design = outputs.get(StageName.ingest)
    if design:
        parsed = bare_design(design)
        if parsed.format == "tscircuit":
            out.append(
                "ERC and DRC: KiCad cannot open a tscircuit design, so only the errors that "
                "tscircuit recorded in the file were read."
            )
        if parsed.board is None:
            out.append("Layout: the design has no board, so no layout rule ran.")
        if StageName.facts in outputs:
            out += [esc(note, 1000) for note in state.facts_notes[TOP_NOTES:]]
    claims = [*(outputs.get(StageName.review) or []), *state.sheet_claims]
    confirmed = outputs.get(StageName.verify)
    if claims:
        kept = {f["id"] for f in confirmed or []}
        if run.stages.get(StageName.verify) != RunStatus.passed:
            for claim in claims:
                if claim["id"] not in kept:
                    out.append(f"Unverified model claim: {esc(claim['title'], 300)}")
    if repair and any(f.origin == "native" for f in unresolved(run.findings)):
        out.append(
            "No repair was tried for native findings, because ERC runs after all repairs, if at "
            "all, and DRC only guards the other repairs."
        )
    if repair and repair.accepted:
        if not (repair.schematic and repair.schematic.erc is not None):
            out.append(
                "ERC was not rerun on the repaired design. Rerun it after you apply the changes."
            )
        if any(a.layout != "updated" for a in repair.accepted) and parsed_board(outputs):
            out.append(
                "DRC was not passed for the repairs marked as circuit only. Update the layout "
                "yourself and rerun it."
            )
        out.append("The full model review was not repeated on the repaired design.")
        if any(e.op == "add_part" for a in repair.accepted for e in a.fix.edits):
            out.append("Parts added by a repair have no datasheet facts and no board placement.")
    return out


def _schematic(repair: RepairResult) -> list[str]:
    """Whether the schematic has the repairs too, or what the user must draw."""
    done = repair.schematic
    if done is None:
        return []
    if done.reason:
        text = (
            f"The schematic was not changed: {esc(done.reason).rstrip('.')}. Make these changes "
            'in it before you use "Update PCB from Schematic", which would otherwise undo '
            "the repairs:"
        )
        return ["", text, "", *(f"- [ ] {esc(line)}" for line in done.steps)]
    names = ", ".join(esc(name) for name in done.changed)
    text = (
        "The schematic with the repairs is in the folder `schematic` of this run. Changed: "
        f"{names}. KiCad's netlist of it differs from yours only in the repaired pins and fields."
    )
    out = ["", text]
    if done.erc:
        out += ["", "ERC reports on the changed schematic, but not on yours:", ""]
        out += [f"- {esc(line, 300)}" for line in done.erc[:TOP_NOTES]]
        if (more := len(done.erc) - TOP_NOTES) > 0:
            out.append(f"- and {more} more")
    elif done.erc is not None:
        out[-1] += " ERC reports nothing new on it."
    if done.notes:
        out += ["", "Notes on the changed schematic:", "", *(f"- {esc(n)}" for n in done.notes)]
    return out


def _rechecks(run: Run, outputs: dict, repair: RepairResult) -> list[str]:
    done = outputs.get(StageName.recheck)
    if not repair.accepted:
        return []
    if not done or run.stages.get(StageName.recheck) != RunStatus.passed:
        return ["", "The final recheck did not complete, so treat these repairs as unproven."]
    titles = {f.id for f in run.findings if f.origin != "native" and not f.is_gap}
    native = sum(f.origin == "native" for f in run.findings)
    extra = f", and all {native} native findings" if native else ""

    def names(ids: list[str]) -> str:
        return ", ".join(f"`{i}`" for i in ids if i in titles) or "none"

    return [
        "",
        f"Rechecked on the repaired copy: {names(done['rechecked'])}",
        "",
        f"Not rechecked on the repaired copy: {names(done['not_rechecked'])}{extra}",
    ]


def _remaining(run: Run) -> str:
    """How many faults are left, and how many of them nothing but a model reports."""
    groups = [g for g in faults(run.findings) if g[0].status in UNRESOLVED]
    left = [g for g in groups if g[0].severity != Severity.info]
    if not left:
        return ""
    text = f": {_number(len(left), 'fault')} remain{'s' if len(left) == 1 else ''}"
    if not (alone := sum(only_model(g) for g in left)):
        return text
    who = "and" if alone == len(left) else f"{alone} of them"
    return f"{text}, {who} only the model says so"


HIDING = {f"{tool}_{what}" for tool in ("drc", "erc") for what in ("rules_off", "excluded")}


def headline(run: Run) -> str:
    """The result, which must not suggest that more was checked than really was."""
    missed = len(run.unchecked_parts)
    head, tail = HEADLINE.get(run.status, f"IN PROGRESS, {run.status}"), ""
    if run.needs_repairs:
        head = "PASSED ONLY WITH REPAIRS"
        tail = ": your source design still has the faults"
    elif run.status == RunStatus.passed and not missed and not unresolved(run.findings):
        tail = ": no faults found"
        if any(f.rule in HIDING for f in run.findings):
            tail += ", but the project hides some KiCad findings"
    elif run.status in (RunStatus.failed, RunStatus.error):
        tail = _remaining(run)
    head += " (deep check)" if run.config.deep else " (standard check)"
    if missed:
        but = "BUT" if run.status == RunStatus.passed else "AND"
        were = "PART WAS" if missed == 1 else "PARTS WERE"
        head += f", {but} {missed} {were} NOT CHECKED AGAINST A DATASHEET"
    return head + tail


# The worker and model with which the benchmark was run.
MEASURED = WorkerChoice(worker="claude-cli", model="claude-sonnet-5-5")


def unmeasured(config: RunConfig) -> str:
    """Says that the accuracy numbers do not hold, if another model looks for or judges faults."""
    usual = WorkerChoice(worker=config.worker, model=config.model)
    used = [config.jobs.get(job, usual) for job in ("review", "facts", "verify")]
    if not (others := dict.fromkeys(c.model for c in used if c != MEASURED)):
        return ""
    return (
        f"Not measured with this model: {', '.join(others)}. "
        f"The accuracy numbers of freppy come from {MEASURED.model} only."
    )


def offer(run: Run) -> str:
    """How to have more parts checked, if a deeper run can do it."""
    if run.config.deep or not run.unchecked_parts:
        return ""
    return (
        "A standard check reads a datasheet only if it can settle a finding. To read those of all "
        f"chips, continue this run with: freppy resume {run.id} --deep"
    )


def ask(run: Run) -> str:
    """How to decide on repairs that nobody may apply unasked."""
    if run.config.require_approval or not any(a.outcome == "needs_human" for a in run.repairs):
        return ""
    return f"Some repairs need your own approval. To decide on them: freppy resume {run.id} --ask"


def render(run: Run, outputs: dict, state: State) -> str:
    repair = None
    if StageName.repair in outputs:
        repair = RepairResult.model_validate(swap(outputs[StageName.repair], lambda filled: {}))
    accepted = repair.accepted if repair else []
    out = [f"# {esc(run.design_path)}", "", f"**Result: {headline(run)}**", ""]
    said = (esc(unmeasured(run.config)), offer(run), ask(run))
    out += [line for more in said if more for line in (more, "")]
    if run.error:
        out += [esc(run.error), ""]
    attempts = repair.attempts if repair else []
    undecided = {a.finding_id: a.reason for a in attempts if a.outcome == Outcome.needs_human}
    groups = faults(run.findings)
    usage = run.usage
    limit = f"{', limit' if usage.unpriced else ' of'} ${run.config.max_cost_usd:.2f}"
    spend = f"{usage.calls} model calls, {usage.price()}{limit}"
    out += [
        *_summary(run, groups, undecided),
        f"- Run `{run.id}`, model {esc(run.config.model)}, {spend}",
        *_uncovered(state),
        "",
        "## Findings",
        "",
    ]
    if not groups:
        out += ["None recorded. See what was not checked below.", ""]
    for severity in (Severity.error, Severity.warning):
        group = [g for g in groups if g[0].severity == severity]
        if group:
            out += [f"### {severity.capitalize()}s: {_by_state(group)}", ""]
            for g in group:
                out += _fault(g, state, undecided)
    notes = [g for g in groups if g[0].severity == Severity.info]
    if notes:
        out += [f"### Notes: {len(notes)}", ""]
        out += [f"- {esc(g[0].title, 300)}{f' (x{len(g)})' if len(g) > 1 else ''}" for g in notes]
        out.append("")

    if attempts:
        out += ["## Repairs", ""]
        original = None
        if accepted and StageName.ingest in outputs:
            original = bare_design(outputs[StageName.ingest])
            out += ["Your design files were not changed. Apply these in your CAD tool:", ""]
            out += [f"- [ ] {step(e, old)}" for e, old in changes(original, repair.design)]
            out += ["", "What the changes are for:", ""]
        for attempt in accepted:
            fixes = ", ".join(f"`{i}`" for i in [attempt.finding_id, *attempt.also_fixed])
            out.append(f"- {esc(attempt.fix.summary).rstrip('.')}. Fixes {fixes}.")
            if attempt.layout != "none":
                out.append(f"  - {esc(attempt.label[0].upper() + attempt.label[1:], 700)}")
            elif attempt.removes:
                out.append(f"  - Contains a removal: {esc(', '.join(attempt.removes))}")
        if any(a.layout == "updated" for a in accepted):
            text = "The rerouted board is `board/repaired.kicad_pcb` in the folder of this run."
            if original and original.format == "kicad":
                text += (
                    " It is a copy of your board file with only the repairs in it."
                )
            else:
                text += " It is a new board file made from your design."
            if any(a.layout == "not_updated" for a in accepted):
                text += " It lacks the repairs marked as circuit only."
            out += ["", text]
        if accepted:
            out += _schematic(repair)
        if notes := [w for w in repair.design.warnings if w.startswith(EXPORTED)]:
            out += ["", "Notes on the rerouted board file:", ""]
            out += [f"- {esc(w.removeprefix(EXPORTED))}" for w in notes]
        if accepted and (left := pending(repair.design)):
            out += ["", "Layout work that is still open:", "", *(f"- {esc(w)}" for w in left)]
        rest = [a for a in attempts if a.outcome not in (Outcome.accepted, "not_recheckable")]
        if rest:
            out += ["", "Not repaired:", ""]
            out += [
                f"- `{a.finding_id}`, round {a.round}, {a.outcome.replace('_', ' ')}: "
                f"{esc(a.reason, 500)}"
                for a in rest
            ]
        out += [*_rechecks(run, outputs, repair), ""]

    out += ["## What was not checked", ""]
    gaps = _not_checked(run, outputs, state, repair)
    out += [f"- {g}" for g in gaps] or ["- No gaps were recorded in the stages above."]
    out += ["", "## Stages", "", "| Stage | State | Result |", "|---|---|---|"]
    for stage, status in run.stages.items():
        note = esc(state.stage_notes.get(stage, ""), 500)
        out.append(f"| {stage} | {STAGE_WORD.get(status, status)} | {note} |")
    return "\n".join(out) + "\n"
