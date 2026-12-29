from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from ..checks import absorbed, same_fault
from ..models import Cite, Design, Finding, FindingStatus, Location, Severity
from .store import digest

RANK = {Severity.info: 0, Severity.warning: 1, Severity.error: 2}
CHECK_FAILED = "check-failed"
REVIEW_INCOMPLETE = "review.incomplete"
NOT_VERIFIED = "Not verified"
AGREED = "Both agree: a code check and the model review found this fault on the same pins."
UNRESOLVED = (FindingStatus.open, FindingStatus.fix_failed)


def _reports_gap(finding: Finding, origin: str) -> bool:
    return finding.rule in (CHECK_FAILED, REVIEW_INCOMPLETE) or (
        origin == "native" and finding.rule.endswith("_not_run")
    )


def unresolved(findings: Iterable[Finding], severity: Severity | None = None) -> list[Finding]:
    return [
        f
        for f in findings
        if f.status in UNRESOLVED
        and f.severity != Severity.info
        and not f.is_gap
        and (severity is None or f.severity == severity)
    ]


def unverified(finding: Finding) -> bool:
    """A claim whose quotes were never compared with the datasheets, because that step failed."""
    return finding.status in UNRESOLVED and finding.verdict.startswith(NOT_VERIFIED)


def only_model(findings: Iterable[Finding]) -> bool:
    """Whether nothing but a model stands behind these findings of one fault."""
    return all(f.proof == "model" for f in findings)


def quoted(finding: Finding) -> Cite | None:
    return next((c for c in finding.evidence if c.page is not None and c.quote), None)


def proven_by(answer: Finding) -> str:
    """What a judged claim rests on; without a quoted page it is only the model's word."""
    return "datasheet" if answer.proof == "datasheet" and quoted(answer) else "model"


def standing(finding: Finding) -> tuple:
    return finding.status, finding.severity, finding.verdict


def agreeing_check(claim: Finding, among: Iterable[Finding]) -> Finding | None:
    """A code check that found the fault of this model claim on the same pins."""
    pins = _pins(claim)
    for f in among:
        theirs = _pins(f)
        if (
            f.origin == "check"
            and f.status in UNRESOLVED
            and not f.is_gap
            and RANK[f.severity] >= RANK[claim.severity]
            and pins
            and theirs
            and (pins <= theirs or theirs <= pins)
            and same_fault(f, claim)
        ):
            return f
    return None


def _pins(finding: Finding) -> set[tuple[str, str]]:
    return {(loc.ref, loc.pin) for loc in finding.locations if loc.ref and loc.pin}


def _places(finding: Finding) -> frozenset[tuple[str | None, str | None, str | None]]:
    return frozenset((loc.ref, loc.pin, loc.net) for loc in finding.locations)


def same(a: Finding, b: Finding) -> bool:
    if a.rule != b.rule:
        return False
    return a.id == b.id or (bool(a.locations) and _places(a) == _places(b))


def overlap(a: Finding, b: Finding) -> bool:
    """Whether two findings concern the same connections, or the same part as a whole."""
    nets = [{loc.net for loc in f.locations if loc.net} for f in (a, b)]
    if all(nets) and not nets[0] & nets[1]:
        return False
    pins = [{(loc.ref, loc.pin) for loc in f.locations if loc.ref} for f in (a, b)]
    if pins[0] & pins[1]:
        return True
    whole = [{ref for ref, pin in side if pin is None} for side in pins]
    refs = [{ref for ref, _ in side} for side in pins]
    return bool(whole[0] & refs[1] or whole[1] & refs[0])


def _joined(a: Finding, b: Finding) -> bool:
    if a.origin == b.origin == "native":
        if (a.severity, a.status) != (b.severity, b.status):
            return False
        refs = [{loc.ref for loc in f.locations} for f in (a, b)]
        if any(refs[0]) or any(refs[1]):
            if a.rule == b.rule and refs[0] == refs[1]:
                return True
            # Library notes repeat for every part; a fault on another part is another fault.
            if a.severity != Severity.info:
                return False
        return _wording(a) == _wording(b)
    return a.origin != b.origin and "native" not in (a.origin, b.origin) and same_fault(a, b)


def _wording(finding: Finding) -> str:
    """KiCad repeats one message per item, differing only in numbers or a name in brackets."""
    return re.sub(r"\d+", "#", re.sub(r"\s*\([^)]*\)", "", finding.title))


def _weight(finding: Finding) -> tuple[int, int, bool]:
    return RANK[finding.severity], len(_places(finding)), finding.origin == "check"


def _stars(
    findings: list[Finding], joined: Callable[[Finding, Finding], bool]
) -> list[list[Finding]]:
    """Each group holds a lead and what joins it directly, so chains do not pull all in."""
    groups: list[list[Finding]] = []
    for f in findings:
        home = next((g for g in groups if joined(g[0], f)), None)
        if home is None:
            groups.append([f])
        else:
            home.append(f)
    return groups


def clusters(findings: list[Finding]) -> list[list[Finding]]:
    """Findings to repair together; the first of each group explains the most."""
    return _stars(sorted(findings, key=_weight, reverse=True), overlap)


def faults(findings: Iterable[Finding]) -> list[list[Finding]]:
    """Findings that report one fault, merged for people; unresolved and worst faults first."""
    shown = [f for f in findings if not f.is_gap]
    covered = absorbed(
        [f for f in shown if f.origin == "native"], [f for f in shown if f.origin == "check"]
    )
    hidden = [f for f in shown if f.id in covered]
    shown = [f for f in shown if f.id not in covered]
    shown.sort(key=lambda f: (f.status in UNRESOLVED, _weight(f)), reverse=True)
    groups = _stars(shown, _joined)
    for f in hidden:
        next(g for g in groups if any(o.id == covered[f.id] for o in g)).append(f)
    return sorted(
        groups,
        key=lambda g: (
            g[0].status not in UNRESOLVED,
            -RANK[g[0].severity],
            g[0].origin == "native",
        ),
    )


def tally(findings: Iterable[Finding]) -> tuple[int, int, int]:
    """Distinct faults: errors and warnings that are left, and repaired ones."""
    leads = [group[0] for group in faults(findings)]
    left = [f.severity for f in leads if f.status in UNRESOLVED]
    fixed = sum(f.status == FindingStatus.fixed for f in leads)
    return left.count(Severity.error), left.count(Severity.warning), fixed


def dismissal_key(finding: Finding) -> str:
    """Changes with the claim itself, so a dismissal never hides a different problem."""
    return digest(
        finding.id,
        finding.rule,
        finding.severity,
        finding.title,
        finding.detail,
        sorted(map(str, _places(finding))),
    )


def find(finding: Finding, among: Iterable[Finding]) -> Finding | None:
    return next((f for f in among if same(f, finding)), None)


def introduced(before: list[Finding], after: list[Finding]) -> list[Finding]:
    """Findings in `after` that are absent from `before` or became more severe."""
    return [
        a
        for a in after
        if not any(same(a, b) and RANK[b.severity] >= RANK[a.severity] for b in before)
    ]


def _exists(design: Design, loc: Location) -> bool:
    if loc.ref is not None:
        part = design.part(loc.ref)
        return part is not None and (loc.pin is None or part.pin(loc.pin) is not None)
    return loc.net is not None and design.net(loc.net) is not None


def grounded(finding: Finding, design: Design) -> bool:
    return any(c.page is not None for c in finding.evidence) or any(
        _exists(design, loc) for loc in finding.locations
    )


def normalise(findings: Iterable[Finding], origin: str, taken: Iterable[str] = ()) -> list[Finding]:
    """URL-safe unique ids, and a status, origin and proof that no producer can choose itself."""
    seen, out = set(taken), []
    for f in findings:
        base = re.sub(r"[^A-Za-z0-9._:+-]+", "-", f.id).strip(".-") or "finding"
        fid, n = base, 2
        while fid in seen:
            fid, n = f"{base}-{n}", n + 1
        seen.add(fid)
        out.append(
            f.model_copy(
                update={
                    "id": fid,
                    "origin": origin,
                    "status": FindingStatus.open,
                    "verdict": "",
                    "proof": "code" if origin in ("check", "native") else "model",
                    "is_gap": f.is_gap or _reports_gap(f, origin),
                },
                deep=True,
            )
        )
    return out
