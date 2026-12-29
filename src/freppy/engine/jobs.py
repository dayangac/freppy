from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from ..models import Build, Event, Run, RunStatus
from .context import Context
from .errors import Conflict, NotFound
from .modules import Modules
from .store import RUN_ID, RunStore

TERMINAL = {RunStatus.passed, RunStatus.failed, RunStatus.error, RunStatus.cancelled}
FOREIGN_POLL = 0.5


class Jobs[J: (Run, Build)]:
    """What runs and builds share: folders, locks, event streams and stopping."""

    folder: str
    store_type: type[RunStore] = RunStore

    def __init__(self, root: Path | str, modules: Modules | None = None) -> None:
        self.root = Path(root).resolve()
        self.modules = modules or Modules()
        self.modules.bind(self.root)
        self.dir = self.root / ".freppy" / self.folder
        self._active: dict[str, Context] = {}

    def _abandon(self, run: J, store: RunStore) -> None:
        """Mark a job that nobody is executing as cancelled."""
        raise NotImplementedError

    def _brief(self, run: J) -> J:
        return run.model_copy(deep=True)

    def _create(self, run: J) -> J:
        store = self.store_type(self.dir, run.id)
        store.dir.mkdir(parents=True)
        ignore = self.root / ".freppy" / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n")
        store.save_run(run)
        return run

    def _refuse_active(self, run_id: str) -> None:
        if run_id in self._active:
            raise Conflict("it is already active")

    def _release(self, ctx: Context) -> None:
        ctx.store.unlock()
        self._active.pop(ctx.run.id, None)
        ctx.notify()

    def listing(self) -> list[J]:
        if not self.dir.is_dir():
            return []
        runs = []
        for folder in self.dir.iterdir():
            if RUN_ID.fullmatch(folder.name):
                try:
                    runs.append(self.get(folder.name, full=False))
                except (NotFound, ValueError):
                    continue
        return sorted(runs, key=lambda r: (r.created, r.id), reverse=True)

    def get(self, run_id: str, *, full: bool = True) -> J:
        """The job as it stands; without `full`, bulky parts may be missing."""
        if ctx := self._active.get(run_id):
            return ctx.run.model_copy(deep=True) if full else self._brief(ctx.run)
        store = self._store(run_id)
        run = store.load_run(full=full)
        if run.status in TERMINAL or run.status == RunStatus.queued or store.locked():
            return run
        # The owner may have finished between the read and the lock probe.
        run = store.load_run(full=full)
        if run.status not in TERMINAL:
            run.status = RunStatus.error
            run.error = "interrupted before it finished; start it again to resume"
        return run

    def interrupted(self, run_id: str) -> bool:
        if run_id in self._active:
            return False
        store = self._store(run_id)
        return store.load_run().status not in TERMINAL and self.get(run_id).status == "error"

    async def wait(self, run_id: str) -> J:
        if ctx := self._active.get(run_id):
            await asyncio.wait([ctx.task])
        return self.get(run_id)

    async def cancel(self, run_id: str) -> J:
        ctx = self._active.get(run_id)
        if ctx:
            if not ctx.cancelling:
                ctx.cancelling = True
                # A task cancelled before its first step would never release the job.
                await asyncio.sleep(0)
                ctx.task.cancel()
            await asyncio.wait([ctx.task])
            return self.get(run_id)
        store = self._store(run_id)
        store.lock()
        try:
            run = store.load_run()
            if run.status not in TERMINAL:
                self._abandon(run, store)
            return run
        finally:
            store.unlock()

    async def shutdown(self) -> None:
        """Stop executing; runs stay resumable, exactly as after a crash."""
        await asyncio.sleep(0)
        tasks = [ctx.task for ctx in self._active.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    def events(self, run_id: str, after: int = 0) -> list[Event]:
        ctx = self._active.get(run_id)
        return (ctx.events if ctx else self._store(run_id).read_events())[max(after, 0) :]

    async def subscribe(self, run_id: str, after: int = 0) -> AsyncIterator[Event]:
        """Replay events after `after`, then follow the run until nobody is executing it."""
        after = max(after, 0)
        store = self._store(run_id)
        while True:
            ctx = self._active.get(run_id)
            changed = ctx.changed if ctx else None
            # Probed before reading, so a last event written in between is not missed.
            foreign = ctx is None and store.locked()
            new = self.events(run_id, after)
            for event in new:
                after = event.seq
                yield event
            if new:
                continue
            if changed:
                await changed.wait()
            elif foreign:
                await asyncio.sleep(FOREIGN_POLL)
            else:
                return

    def _store(self, run_id: str) -> RunStore:
        store = self.store_type(self.dir, run_id)
        if not store.exists():
            raise NotFound(f"no such run: {run_id}")
        return store
