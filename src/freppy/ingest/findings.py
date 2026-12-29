from __future__ import annotations

import hashlib
from collections import Counter

from freppy.models import Finding


class FindingIds:
    """Ids depend only on what was found, so a rerun gives the same ones."""

    def __init__(self) -> None:
        self._seen: Counter[str] = Counter()

    def make(self, rule: str, *identity: str) -> str:
        digest = hashlib.sha256("\x1f".join([rule, *identity]).encode()).hexdigest()[:12]
        self._seen[digest] += 1
        repeat = self._seen[digest]
        return f"native-{digest}" + (f"-{repeat}" if repeat > 1 else "")


def by_severity(findings: list[Finding]) -> list[Finding]:
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(findings, key=lambda f: (order[f.severity], f.rule, f.id))
