from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import (
    Design,
    Event,
    EventType,
    Finding,
    FindingStatus,
    PartFacts,
    Run,
    RunStatus,
    StageName,
    StageResult,
)
from .budget import BudgetWorker
from .findings import dismissal_key, faults, standing
from .modules import Modules
from .store import RunStore, State


@dataclass
class Context:
    """Everything one executing run needs. Only the event loop thread touches it."""

    run: Run
    store: RunStore
    state: State
    modules: Modules
    events: list[Event]
    worker: BudgetWorker | None = None
    design: Design | None = None
    repaired: Design | None = None
    facts: dict[str, PartFacts] = field(default_factory=dict)
    outputs: dict[StageName, Any] = field(default_factory=dict)
    partial: Callable[[], Any] | None = None
    pending: dict[str, asyncio.Future[bool]] = field(default_factory=dict)
    stage: StageName | None = None
    stop: str | None = None
    cancelling: bool = False
    task: asyncio.Task[Run] | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    previous: dict[str, Finding] = field(default_factory=dict)

    def emit(
        self, type_: EventType, data: dict[str, Any] | None = None, stage: StageName | None = None
    ) -> None:
        if type_ not in (EventType.finding, EventType.log):
            self.group()
        event = Event(
            seq=len(self.events) + 1,
            ts=time.time(),
            run_id=self.run.id,
            type=type_,
            stage=stage or self.stage,
            data=data or {},
        )
        if self._changes_run(type_, event.data):
            self.store.save_run(self.run)
        self.store.append_event(event)
        self.events.append(event)
        self.notify()

    def _changes_run(self, type_: EventType, data: dict[str, Any]) -> bool:
        return True

    def cache(self) -> Path:
        """Datasheets and facts of this workspace."""
        folder = self.store.dir.parent.parent / "cache"
        folder.mkdir(exist_ok=True)
        return folder

    def group(self) -> None:
        self.run.faults = [[f.id for f in g] for g in faults(self.run.findings)]

    def notify(self) -> None:
        waiting, self.changed = self.changed, asyncio.Event()
        waiting.set()

    def log(self, message: str) -> None:
        self.emit(EventType.log, {"message": message})

    def put(self, finding: Finding, by: StageName | None = None) -> Finding:
        """Add or replace a finding by id and announce it if it differs from what was known.

        The effect is credited to `by`, or else to the stage that is running.
        """
        if settled := dismissal_key(finding) in self.state.dismissals:
            finding = finding.model_copy(update={"status": FindingStatus.dismissed})
        for i, old in enumerate(self.run.findings):
            if old.id == finding.id:
                self.run.findings[i] = finding
                # What the user dismissed is no stage's work.
                if standing(old) != standing(finding) and not settled:
                    self._credit(by, "changed", finding.id)
                break
        else:
            self.run.findings.append(finding)
            self._credit(by, "added", finding.id)
            # Grouping all findings on every new one is slow, so it waits for the next event.
            if not finding.is_gap:
                self.run.faults.append([finding.id])
        if self.previous.get(finding.id) != finding:
            self.previous[finding.id] = finding.model_copy(deep=True)
            self.emit(EventType.finding, {"finding": finding.model_dump(mode="json")})
        return finding

    def _credit(self, by: StageName | None, effect: str, finding_id: str) -> None:
        if stage := by or self.stage:
            ids = getattr(self.run.results.setdefault(stage, StageResult()), effect)
            if finding_id not in ids:
                ids.append(finding_id)

    def finding(self, finding_id: str) -> Finding | None:
        return next((f for f in self.run.findings if f.id == finding_id), None)

    def set_status(self, status: RunStatus) -> None:
        self.run.status = status
        if self.stage:
            self.run.stages[self.stage] = status
        self.store.save_run(self.run)
        self.notify()

    async def approval(self, finding_id: str, fix: Any) -> bool:
        future = asyncio.get_running_loop().create_future()
        self.pending[finding_id] = future
        self.set_status(RunStatus.waiting)
        self.emit(
            EventType.approval_requested,
            {"finding_id": finding_id, "fix": fix.model_dump(mode="json")},
        )
        try:
            return await future
        finally:
            self.pending.pop(finding_id, None)

    def resolve(self, finding_id: str, approve: bool) -> bool:
        future = self.pending.get(finding_id)
        if future is None or future.done():
            return False
        self.set_status(RunStatus.running)
        self.emit(EventType.approval_resolved, {"finding_id": finding_id, "approve": approve})
        future.set_result(approve)
        return True
