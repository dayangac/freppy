from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from ...models import Design, Finding, Location, Machine, Severity
from .rules import FILE, PASSIVES, SIZES, Rules

_KICAD_SIZE = re.compile(r"(?:^|[_:])(\d{4,5})_(\d{4})Metric")
_TWO_LEADS = re.compile(r"(?:[RCLD]|FB|LED)\d+")
# Loose enough that only the project's own limits can fail.
_ANY = Machine(name=FILE, kind="fab", max_layers=99, min_track=0, min_gap=0, min_drill=0,
               min_hole_gap=0)  # fmt: skip


def passive_size(footprint: str | None) -> str | None:
    """The inch size in a KiCad chip footprint name, or None if the name does not tell."""
    found = _KICAD_SIZE.search(footprint or "")
    return found[1] if found and PASSIVES.get(found[1]) == found[2] else None


def _small_passives(design: Design, rules: Rules, severity: Severity) -> list[Finding]:
    least = rules.limits.min_passive
    if least is None:
        return []
    found = []
    for part in design.parts:
        size = passive_size(part.footprint) if _TWO_LEADS.fullmatch(part.ref) else None
        if size is None or part.dnp or SIZES.index(size) >= SIZES.index(least):
            continue
        name = hashlib.sha256(f"{part.ref}|{size}|{least}".encode()).hexdigest()[:10]
        found.append(
            Finding(
                id=f"house.passive-{name}", rule="house.passive", severity=severity,
                title=f"{part.ref} is smaller than the project allows",
                detail=f"{part.ref} is {size}; {FILE} asks for {least} or larger.",
                locations=[Location(ref=part.ref)],
            )
        )  # fmt: skip
    return found


def house_findings(
    design: Design, rules: Rules, severity: Severity = Severity.warning
) -> list[Finding]:
    """Where a design breaks the limits of its project file."""
    from ...machine import check_machine

    found = _small_passives(design, rules, severity)
    limits = rules.limits.model_dump(exclude_none=True, exclude={"min_passive"})
    if limits and design.board:
        kinds = {
            "min_track": "machine.track", "min_gap": "machine.gap", "min_drill": "machine.drill",
            "edge_clearance": "machine.edge", "max_layers": "machine.layers",
        }  # fmt: skip
        wanted = {kinds[name] for name in limits}
        for f in check_machine(design, _ANY.model_copy(update=limits)):
            if f.rule in wanted:
                rule = f.rule.replace("machine.", "house.")
                name = f.id.replace("machine.", "house.")
                found.append(f.model_copy(update={"id": name, "rule": rule, "severity": severity}))
    return found


@dataclass(frozen=True)
class HouseCheck:
    """Adds the project's limits to a check of the machine. Can be sent to another process."""

    rules: Rules
    inner: Any

    def __call__(self, design: Design, machine: Machine) -> list[Finding]:
        return [*self.inner(design, machine), *house_findings(design, self.rules, Severity.error)]
