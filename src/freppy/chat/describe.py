from __future__ import annotations

from typing import Any

from ..engine.findings import RANK, UNRESOLVED, faults, unresolved
from ..engine.report import counts, step
from ..ingest import NEEDS_REFILLING
from ..models import (
    Build,
    Candidate,
    Design,
    Finding,
    FindingStatus,
    Outline,
    Part,
    PartFacts,
    Pin,
    Run,
    RunStatus,
    Severity,
    Target,
)

MAX_FINDINGS = 20
MAX_NODES = 30
MAX_PINS = 80
MAX_TEXT = 600
UNDRIVEN = "erc_power_pin_not_driven"
UNDRIVEN_MEANS = (
    "KiCad sees no source for this supply. Often only a PWR_FLAG mark is missing in the schematic, "
    "so this does not prove a fault on the board."
)
UNPROVEN = (
    "Nobody has proven that this circuit does what you described. Check it before you order it."
)


def clip(value: Any, limit: int = MAX_TEXT) -> Any:
    """The same data with every long string cut."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[: limit - 3] + "..."
    if isinstance(value, dict):
        return {clip(str(k), 120): clip(v, limit) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [clip(v, limit) for v in value]
    return value


def number(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def size(design: Design) -> dict[str, float] | None:
    points = [p for ring in (design.board.outline if design.board else []) for p in ring]
    if not points:
        return None
    xs, ys = zip(*points, strict=True)
    return {"width_mm": round(max(xs) - min(xs), 2), "height_mm": round(max(ys) - min(ys), 2)}


def design_brief(design: Design) -> dict[str, Any]:
    return {
        "name": design.name,
        "format": design.format,
        "parts": len(design.parts),
        "nets": len(design.nets),
        "board": size(design) or ("no outline" if design.board else "none, circuit only"),
        "copper_layers": sum(n.endswith(".Cu") for n in design.board.layers) if design.board else 0,
        "warnings": design.warnings[:5],
    }


def parts_list(design: Design) -> list[dict[str, str]]:
    return [{"ref": p.ref, "value": p.value} for p in design.parts[:150]]


def _locations(finding: Finding) -> list[dict[str, Any]]:
    return [loc.model_dump(exclude_none=True) for loc in finding.locations[:12]]


def _status(finding: Finding) -> str:
    if finding.status == FindingStatus.fixed:
        return "repaired on a copy only, still in the user's files"
    if finding.status == FindingStatus.fix_failed:
        return "open, a repair was tried and did not work"
    return finding.status.value


def finding_line(group: list[Finding]) -> dict[str, Any]:
    f = group[0]
    line = {
        "id": f.id,
        "severity": f.severity.value,
        "status": _status(f),
        "title": clip(f.title, 200),
        "refs": sorted({loc.ref for loc in f.locations if loc.ref})[:8],
        "found_by": f.origin,
    }
    if f.rule == UNDRIVEN:
        line["meaning"] = UNDRIVEN_MEANS
    return line | ({"times": len(group)} if len(group) > 1 else {})


def _connections(design: Design, finding: Finding) -> list[dict[str, Any]]:
    """The pins a finding is about; a small part is shown whole."""
    out = []
    for ref in dict.fromkeys(loc.ref for loc in finding.locations if loc.ref):
        part = design.part(ref)
        named = {loc.pin for loc in finding.locations if loc.ref == ref}
        pins = [p for p in part.pins if len(part.pins) <= 4 or p.number in named] if part else []
        if pins:
            out.append(
                {"ref": ref, "value": part.value, "pins": [_pin(design, ref, p) for p in pins]}
            )
    return out[:6]


def finding_data(finding: Finding, run: Run, design: Design | None = None) -> dict[str, Any]:
    data = {
        "id": finding.id,
        "severity": finding.severity.value,
        "status": _status(finding),
        "title": finding.title,
        "detail": finding.detail,
        "locations": _locations(finding),
        "found_by": finding.origin,
        "confidence": finding.confidence,
        "verdict": finding.verdict,
        "evidence": [c.model_dump(exclude_none=True) for c in finding.evidence[:5]],
    }
    if design:
        data["connections_now"] = _connections(design, finding)
    if finding.is_gap:
        data["note"] = "This marks something that was not checked, not a fault."
    if finding.fix:
        data["proposed_repair"] = {
            "summary": finding.fix.summary,
            "steps": [step(e, fmt=str) for e in finding.fix.edits],
        }
    tried = [a for a in run.repairs if a.finding_id == finding.id]
    if tried:
        data["repair_attempts"] = [
            {"outcome": a.outcome, "reason": a.reason, "layout": a.layout} for a in tried[-3:]
        ]
    return data


# "failed" would read as if the check itself had broken off.
CHECK_WORDS = {
    RunStatus.passed: "finished, no fault is left open",
    RunStatus.failed: "finished, the board has open findings",
    RunStatus.error: "broke off, no result",
    RunStatus.cancelled: "cancelled, no result",
}
BUILD_WORDS = {
    RunStatus.passed: "finished with a board",
    RunStatus.failed: "finished without a board",
    RunStatus.error: "broke off",
    RunStatus.cancelled: "cancelled",
}
TOP_FINDINGS = 3


def check_outcome(run: Run, *, coverage: bool = True) -> str:
    """One plain sentence that never suggests more was checked than really was."""
    if run.status == RunStatus.cancelled:
        return "The check was cancelled, so there is no result"
    text = counts(run)
    if run.status == RunStatus.error:
        text = f"Did not finish, so this is no pass: {run.error or 'unknown error'}. So far: {text}"
    elif run.needs_repairs:
        text = f"Passes only with repairs that your files do not have yet: {text}"
    elif run.status == RunStatus.passed and not unresolved(run.findings):
        text = "No faults found"
    if coverage and (missed := len(run.unchecked_parts)):
        were = "was" if missed == 1 else "were"
        text += f". {number(missed, 'part')} {were} not checked against a datasheet"
    return text


def check_targets(run: Run) -> list[Target]:
    return [Target(tab="findings", run_id=run.id)]


def build_targets(build: Build) -> list[Target]:
    tab = "board" if build.best else "layouts" if build.candidates else "steps"
    return [Target(tab=tab, build_id=build.id, candidate_id=build.best)]


def fresh_check(run: Run) -> dict[str, Any]:
    """A result to announce: only what an answer should hold, so that it stays short."""
    left = [g for g in faults(run.findings) if g[0].status in UNRESOLVED]
    left = [g for g in left if g[0].severity != Severity.info]
    left.sort(key=lambda g: (-RANK[g[0].severity], g[0].rule == UNDRIVEN))
    others = [g[0].severity for g in left[TOP_FINDINGS:]]
    data = check_brief(run) | {
        "outcome": clip(check_outcome(run, coverage=False)),
        "worst_findings": [finding_line(g) for g in left[:TOP_FINDINGS]],
        "other_open_findings": {
            "errors": others.count(Severity.error),
            "warnings": others.count(Severity.warning),
            "note": "known, and listed in the panel; give only their number, the user can ask",
        },
    }
    del data["findings"], data["findings_left_out"]
    if run.status in (RunStatus.passed, RunStatus.failed):
        del data["not_checked"], data["parts_without_datasheet"]
    return data


def check_brief(run: Run) -> dict[str, Any]:
    groups = faults(run.findings)
    gaps = [f for f in run.findings if f.is_gap]
    return {
        "run": run.id,
        "design": run.design_path,
        "status": CHECK_WORDS.get(run.status, run.status.value),
        "deep": run.config.deep,
        "outcome": clip(check_outcome(run)),
        "findings": [finding_line(g) for g in groups[:MAX_FINDINGS]],
        "findings_left_out": max(len(groups) - MAX_FINDINGS, 0),
        "repairs_tried_on_a_copy": [
            {
                "finding": a.finding_id,
                "repair": clip(a.fix.summary, 200),
                "outcome": a.outcome,
                "reason": clip(a.reason, 200),
            }
            for a in run.repairs
            if a.fix
        ][:12],
        "parts_without_datasheet": {
            "count": len(run.unchecked_parts),
            "refs": run.unchecked_parts[:40],
        },
        "not_checked": [clip(f.title, 200) for f in gaps[:8]] + clip(run.not_checked[:5], 300),
        "cost_usd": round(run.usage.cost_usd, 2),
    }


def _touches(finding: Finding, ref: str | None = None, net: str | None = None) -> bool:
    return any((ref and loc.ref == ref) or (net and loc.net == net) for loc in finding.locations)


def _findings_on(run: Run | None, **where: str) -> list[dict[str, Any]] | str:
    if run is None:
        return "unknown, this design has not been checked"
    on = [g for g in faults(run.findings) if any(_touches(f, **where) for f in g)]
    return [finding_line(g) for g in on[:MAX_FINDINGS]]


def _pin_names(design: Design, net_name: str, but: str) -> str:
    net, out = design.net(net_name), []
    for n in net.nodes if net else []:
        part = design.part(n.ref)
        if part and n.ref != but:
            pin = part.pin(n.pin)
            name = f" {pin.name}" if pin and pin.name and pin.name != n.pin else ""
            out.append(f"{n.ref} pin {n.pin}{name}")
    more = f" and {len(out) - 6} more" if len(out) > 6 else ""
    return ", ".join(out[:6]) + more or "nothing else"


def _beyond(design: Design, part: Part | None, pin: str) -> str:
    """Where a two-pin part leads, because a signal rarely ends at a resistor."""
    others = [p for p in part.pins if p.number != pin and p.net] if part else []
    if len(others) != 1 or len(part.pins) != 2:
        return ""
    net = others[0].net
    return f" (through {part.ref} to net {net}: {_pin_names(design, net, part.ref)})"


def _pin(design: Design, ref: str, pin: Pin) -> dict[str, Any]:
    data = {"number": pin.number, "name": pin.name, "net": pin.net}
    if pin.no_connect:
        data["no_connect_mark"] = True
    return data | ({"also_on_net": _others(design, pin.net, ref, pin.number)} if pin.net else {})


def _others(design: Design, net_name: str, ref: str, pin: str) -> list[str]:
    net = design.net(net_name)
    nodes = [n for n in net.nodes if (n.ref, n.pin) != (ref, pin)] if net else []
    out = []
    for n in nodes[:8]:
        part = design.part(n.ref)
        found = part.pin(n.pin) if part else None
        name = f" {found.name}" if found and found.name and found.name != n.pin else ""
        out.append(f"{n.ref} pin {n.pin}{name}{_beyond(design, part, n.pin)}")
    return out + ([f"and {len(nodes) - 8} more"] if len(nodes) > 8 else [])


def part_data(
    design: Design, ref: str, run: Run | None, facts: dict[str, PartFacts]
) -> dict[str, Any]:
    part = design.part(ref)
    data = {
        "ref": part.ref,
        "value": part.value,
        "mpn": part.mpn,
        "footprint": part.footprint,
        "library": part.lib_id,
        "not_fitted": part.dnp,
        "pins": [_pin(design, ref, p) for p in part.pins[:MAX_PINS]],
        "pins_left_out": max(len(part.pins) - MAX_PINS, 0),
        "findings": _findings_on(run, ref=ref),
    }
    if part.placement:
        data["placement"] = part.placement.model_dump()
    if known := facts.get(ref):
        data["datasheet"] = {
            "source": known.source,
            "limits": [
                lim.model_dump(exclude_none=True, exclude={"cite"})
                | ({"page": lim.cite.page} if lim.cite and lim.cite.page else {})
                for lim in known.limits[:25]
            ],
            "pin_requirements": [
                {"pin": p.number, "name": p.name, "requirement": p.requirement}
                for p in [*known.pins, *known.requirements]
                if p.requirement
            ][:25],
        }
    elif run:
        data["datasheet"] = "none was read for this part, so its limits are not known"
    return data


def net_data(design: Design, name: str, run: Run | None) -> dict[str, Any]:
    net = design.net(name)
    nodes = []
    for n in net.nodes[:MAX_NODES]:
        part = design.part(n.ref)
        pin = part.pin(n.pin) if part else None
        node = {"ref": n.ref, "value": part.value if part else "", "pin": n.pin}
        node["name"] = pin.name if pin else ""
        if beyond := _beyond(design, part, n.pin):
            node["leads"] = beyond.strip(" ()")
        nodes.append(node)
    data = {
        "name": net.name,
        "pins": nodes,
        "pins_left_out": max(len(net.nodes) - MAX_NODES, 0),
        "findings": _findings_on(run, net=name),
    }
    if design.board:
        tracks = [t for t in design.board.tracks if t.net == name]
        data["track_widths_mm"] = sorted({round(t.width, 3) for t in tracks})
        data["vias"] = sum(v.net == name for v in design.board.vias)
    return data


def layout_line(candidate: Candidate, build: Build) -> dict[str, Any]:
    return {
        "id": candidate.id,
        "best": candidate.id == build.best,
        "legal": candidate.legal,
        "score": round(candidate.score, 1) if candidate.score is not None else None,
        "metrics": {k: round(v, 2) for k, v in candidate.metrics.items()},
        "lost_because": candidate.lost_because,
        "idea": candidate.note,
        "unrouted": len(candidate.unrouted),
    }


def layout_data(candidate: Candidate, build: Build) -> dict[str, Any]:
    return layout_line(candidate, build) | {
        "reached_step": candidate.step,
        "findings": [
            {"severity": f.severity.value, "title": f.title, "detail": f.detail}
            for f in candidate.findings
            if f.severity != Severity.info
        ][:MAX_FINDINGS],
    }


def build_outcome(build: Build) -> str:
    tried, legal = len(build.candidates), sum(c.legal for c in build.candidates)
    tail = f" ({number(tried, 'layout')} tried, {legal} legal)" if tried else ""
    if build.status == RunStatus.passed:
        if build.reasons:
            why = clip("; ".join(build.reasons), 600)
            return f"Board made, but the function of some pins is not known{tail}: {why}"
        return f"Board made, KiCad's design rule check accepts it{tail}"
    if build.status == RunStatus.cancelled:
        return "The build was cancelled, so there is no board"
    why = build.reasons[0] if build.reasons else build.error or "no legal board was found"
    word = "Did not finish" if build.status == RunStatus.error else "No finished board"
    return clip(f"{word}{tail}: {why}", 400)


def outline_line(outline: Outline | None) -> Any:
    if outline is None:
        return "as described"
    line = outline.model_dump(exclude_none=True, exclude={"points"})
    return line | ({"corners": len(outline.points)} if outline.points else {})


def build_brief(build: Build, notes: dict[str, Any], board: Design | None) -> dict[str, Any]:
    best = next((c for c in build.candidates if c.id == build.best), None)
    data = {
        "build": build.id,
        "status": BUILD_WORDS.get(build.status, build.status.value),
        "outcome": build_outcome(build),
        "reasons": clip(build.reasons[:6]),
        "kicad_drc": build.kicad,
        "best_layout": layout_line(best, build) if best else None,
        "machine": build.config.machine,
        "outline_asked": outline_line(build.config.outline),
        "layers_asked": build.config.layers or "as described",
        "cost_usd": round(build.usage.cost_usd, 2),
        **{k: v for k, v in notes.items() if v},
    }
    if board:
        data["board"] = design_brief(board) | {"parts_list": parts_list(board)}
        # KiCad has filled the zones in the board file, only the stored layout has them open.
        data["board"]["warnings"] = [w for w in board.warnings if NEEDS_REFILLING not in w][:5]
    return data
