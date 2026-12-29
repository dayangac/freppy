from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ...models import Finding, Location, Severity


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Accepted(Model):
    """A finding that somebody decided to live with, and why."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    design: str
    id: str
    rule: str
    severity: Severity
    title: str
    places: list[Location] = []
    reason: str = Field(min_length=1, max_length=2000)

    def finding(self) -> Finding:
        return Finding(
            id=self.id, rule=self.rule, severity=self.severity, title=self.title, detail="",
            locations=self.places,
        )  # fmt: skip


class Baseline(Model):
    version: Literal[1] = 1
    accepted: list[Accepted] = Field([], max_length=20_000)


class Item(Model):
    """`new` counts, `known` is in the base revision too, `accepted` is in the baseline file."""

    finding: Finding
    state: Literal["new", "known", "accepted"] = "new"
    reason: str = ""
    file: str = ""
    line: int = 1


class Checked(Model):
    """One design. `problems` are checks that did not run, so the result is not complete."""

    design: str
    items: list[Item] = []
    gone: list[Finding] = []
    changes: list[str] = []
    unused: list[Accepted] = []
    problems: list[str] = []
    notes: list[str] = []
    seconds: float = 0


class Report(Model):
    version: str
    base: str | None = None
    fail_on: Severity = Severity.error
    designs: list[Checked] = []
    # Files of designs that the base revision has and this one does not.
    deleted: list[str] = []
    notes: list[str] = []

    def fails(self, item: Item) -> bool:
        rank = [Severity.info, Severity.warning, Severity.error]
        return item.state == "new" and rank.index(item.finding.severity) >= rank.index(self.fail_on)

    @property
    def failing(self) -> int:
        return sum(self.fails(i) for d in self.designs for i in d.items)

    @property
    def broken(self) -> bool:
        return not self.designs or any(d.problems for d in self.designs)

    @property
    def exit_code(self) -> int:
        return 1 if self.failing else 2 if self.broken else 0
