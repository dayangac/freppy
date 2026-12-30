from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..engine import Engine
from ..engine.jobs import Jobs
from ..models import (
    Build,
    Event,
    EventType,
    Fix,
    Run,
    RunStatus,
    StageName,
    Target,
    Usage,
)
from .describe import clip, number

STAGE_TEXT = {
    StageName.ingest: "Reading the design",
    StageName.native: "Running KiCad's own checks",
    StageName.facts: "Reading datasheets",
    StageName.checks: "Checking the circuit",
    StageName.review: "Reviewing the circuit",
    StageName.verify: "Verifying the findings",
    StageName.repair: "Trying repairs on a copy",
    StageName.recheck: "Checking the repaired copy",
    StageName.report: "Writing the report",
}
STEP_TEXT = {
    "spec": "Reading the description",
    "parts": "Choosing parts",
    "netlist": "Connecting the parts",
    "facts": "Reading datasheets",
    "layout": "Planning layouts",
    "search": "Trying layouts",
}
SEARCH_SECONDS = 1.0


@dataclass
class Job:
    """A check or a build that the chat started, followed through its own events."""

    kind: str
    id: str
    item_id: str
    cap: float
    before: Usage
    free: bool = False
    started: float = field(default_factory=time.monotonic)
    text: str = ""
    targets: list[Target] = field(default_factory=list)
    done: bool = False
    approval: tuple[str, Fix] | None = None
    told: set[str] = field(default_factory=set)
    notes: dict[str, Any] = field(default_factory=dict)
    tried: int = 0
    legal: int = 0
    task: asyncio.Task | None = None
    _sent: float = 0

    def jobs(self, engine: Engine) -> Jobs:
        return engine if self.kind == "check" else engine.builds

    def link(self, tab: str, **more: Any) -> Target:
        name = "run_id" if self.kind == "check" else "build_id"
        return Target(tab=tab, **{name: self.id}, **more)

    def progress(self, found: Run | Build) -> dict[str, Any]:
        """How far it is, as facts. Nobody knows how long the rest takes."""
        data: dict[str, Any] = {
            "kind": self.kind,
            "id": self.id,
            "now": "it has just ended, its result comes after this answer"
            if self.done
            else self.text,
            "waits_for_approval_of": self.approval[0] if self.approval else None,
            "seconds_so_far": round(time.monotonic() - self.started),
            "spent_usd": round(found.usage.cost_usd - self.before.cost_usd, 2),
            "may_spend_usd": round(self.cap, 2),
            "time_left": "not known",
        }
        if isinstance(found, Run):
            ended = {RunStatus.queued, RunStatus.running, RunStatus.waiting}
            data["design"] = found.design_path
            data["stages_ended"] = [s.value for s, how in found.stages.items() if how not in ended]
            data["stages_not_ended"] = [
                s.value for s in StageName if s.value not in data["stages_ended"]
            ]
        else:
            data |= {
                "layouts_tried": self.tried,
                "layouts_legal": self.legal,
                "layouts_asked_for": found.config.candidates,
            }
        return data

    def take(self, event: Event) -> bool:
        """Learn from one event; true if the user should see a change now."""
        if self.kind == "check":
            return self._take_check(event)
        return event.type == EventType.author and self._take_build(event.data)

    def _take_check(self, event: Event) -> bool:
        if event.type == EventType.stage_started:
            self.text = STAGE_TEXT[event.stage]
        elif event.type == EventType.approval_requested:
            self.approval = event.data["finding_id"], Fix.model_validate(event.data["fix"])
            self.text = "A proposed repair needs your decision"
            self.targets = [self.link("findings", finding_id=self.approval[0])]
        elif event.type == EventType.approval_resolved:
            self.approval = None
            self.text = STAGE_TEXT[StageName.repair]
        else:
            return False
        return True

    def _take_build(self, data: dict[str, Any]) -> bool:
        kind = data.get("type")
        if kind == "step_started":
            self.text = STEP_TEXT.get(data["step"], self.text)
            if data["step"] == "search":
                self.targets = [self.link("layouts")]
            return True
        if kind == "requirements":
            names = ("assumptions", "questions", "impossible")
            self.notes |= {k: clip(data.get(k), 300) for k in names}
            return False
        if kind == "assumptions":
            self.notes["assumptions"] = clip(data["assumptions"], 300)
            return False
        if kind == "candidate":
            self.tried += 1
            self.legal += bool(data.get("legal"))
            self.text = f"Trying layouts: {number(self.tried, 'layout')} tried, {self.legal} legal"
            now = time.monotonic()
            if now - self._sent < SEARCH_SECONDS:
                return False
            self._sent = now
            return True
        if kind == "repair":
            self.text = "Nothing was legal yet, planning other layouts"
            return True
        return False

    async def follow(self, engine: Engine, after: int, changed: Callable[[bool], None]) -> None:
        """Call `changed` for each change, and once more when nobody executes the job."""
        try:
            async for event in self.jobs(engine).subscribe(self.id, after):
                try:
                    news = self.take(event)
                except (KeyError, TypeError, ValueError):
                    continue
                if news:
                    changed(True)
        finally:
            self.done, self.approval = True, None
            changed(False)
