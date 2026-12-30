from __future__ import annotations

import hashlib
import importlib
import logging
import pkgutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..models import Cite, Design, Finding, Fix, Location, PartFacts, Severity
from .circuit import Circuit
from .coverage import gaps

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hit:
    title: str
    detail: str
    locations: list[Location]
    evidence: list[Cite]
    confidence: float
    severity: Severity | str | None = None
    fix: Fix | None = None
    is_gap: bool = False


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: Severity
    needs: frozenset[str]
    find: Callable[[Circuit], Iterable[Hit]]


RULES: dict[str, Rule] = {}


def rule(id: str, title: str, severity: str, needs: Iterable[str] = ()):
    """Register a check. `needs` may name "facts" or "board"; without them the rule is skipped."""

    def register(find: Callable[[Circuit], Iterable[Hit]]):
        if id in RULES:
            raise ValueError(f"duplicate rule {id}")
        RULES[id] = Rule(id, title, Severity(severity), frozenset(needs), find)
        return find

    return register


def finding_id(rule_id: str, locations: list[Location]) -> str:
    places = sorted(f"{loc.ref or ''}|{loc.pin or ''}|{loc.net or ''}" for loc in locations)
    digest = hashlib.sha256("\n".join([rule_id, *places]).encode()).hexdigest()
    return f"{rule_id}-{digest[:10]}"


def run_checks(design: Design, facts: dict[str, PartFacts]) -> list[Finding]:
    from . import rules

    for module in pkgutil.iter_modules(rules.__path__):
        importlib.import_module(f"{rules.__name__}.{module.name}")

    circuit = Circuit(design, facts)
    have = {name for name, present in (("facts", facts), ("board", design.board)) if present}
    found: dict[str, Finding] = {}
    for item in sorted(RULES.values(), key=lambda r: r.id):
        if not item.needs <= have:
            continue
        try:
            hits = list(item.find(circuit))
        except Exception as error:
            log.exception("check %s failed", item.id)
            hits = []
            crash = _crash(item, error)
            found[crash.id] = crash
        for hit in hits:
            key = finding_id(item.id, hit.locations)
            found.setdefault(
                key,
                Finding(
                    id=key,
                    rule=item.id,
                    severity=hit.severity or item.severity,
                    title=hit.title,
                    detail=hit.detail,
                    locations=hit.locations,
                    evidence=hit.evidence,
                    confidence=hit.confidence,
                    fix=hit.fix,
                    is_gap=hit.is_gap,
                ),
            )
    found |= {gap.id: gap for gap in gaps(circuit)}
    order = list(Severity)
    return sorted(found.values(), key=lambda f: (order.index(f.severity), -f.confidence, f.id))


def _crash(item: Rule, error: Exception) -> Finding:
    return Finding(
        id=f"check-failed-{item.id}",
        rule="check-failed",
        severity=Severity.info,
        title=f"Check {item.id} did not run",
        detail=f'"{item.title}" stopped with {type(error).__name__}, so it covers nothing here.',
        evidence=[Cite(source="design", quote=str(error)[:200])],
    )
