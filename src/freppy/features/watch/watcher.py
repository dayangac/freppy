from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict

from ...engine.errors import Conflict
from ...models import Finding
from ..diff.compare import compare
from ..diff.kept import digest_of, kept_findings
from ..diff.model import FindingChanges
from ..diff.sources import Loaded, compare_findings, load_file
from ..diff.words import change_line, headline
from ..workers.rules import FILE
from .files import Stamp, copy_to, last_saved, stamp, watched_files

if TYPE_CHECKING:
    from ...engine import Engine

EVERY = 0.5
# KiCad saves board, schematic and project one after the other.
QUIET = 0.7
AGAIN = 0.5
GIVE_UP = 10.0
MOST = 4
MOST_CHANGES = 30


class WatchState(BaseModel):
    """`findings` compares the last two saves; after the first check everything is in `same`."""

    model_config = ConfigDict(extra="forbid")

    design_path: str
    status: Literal["checking", "watching", "stopped"] = "checking"
    checks: int = 0
    saved: float | None = None
    checked: float | None = None
    # From the save to the result.
    seconds: float | None = None
    summary: str = ""
    changes: list[str] = []
    findings: FindingChanges = FindingChanges()
    problem: str | None = None
    # The design is not under this name any more; it is still looked for.
    gone: bool = False


class _NotReady(Exception):
    pass


class Watch:
    """Follows the files of one design. It only reads them, and checks a copy."""

    def __init__(self, engine: Engine, path: Path, name: str) -> None:
        self.engine, self.path = engine, path
        self.state = WatchState(design_path=name)
        self._before: tuple[Loaded, list[Finding], str | None] | None = None
        self._queues: set[asyncio.Queue[WatchState]] = set()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self.run(), name=f"watch {self.path}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._tell(status="stopped")

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def _tell(self, **news) -> None:
        self.state = self.state.model_copy(update=news)
        for queue in self._queues:
            queue.put_nowait(self.state)

    async def states(self) -> AsyncIterator[WatchState]:
        """The state now and after each change, until the watch stops."""
        queue: asyncio.Queue[WatchState] = asyncio.Queue()
        self._queues.add(queue)
        try:
            state = self.state
            while True:
                yield state
                if state.status == "stopped":
                    return
                state = await queue.get()
        finally:
            self._queues.discard(queue)

    async def run(self) -> None:
        try:
            await self._follow()
        except Exception as exc:  # noqa: BLE001
            self._tell(status="stopped", problem=str(exc) or type(exc).__name__)

    async def _follow(self) -> None:
        source = await asyncio.to_thread(self._source)
        files = await asyncio.to_thread(self._files, source)
        seen = None
        while True:
            now = await asyncio.to_thread(stamp, files)
            if now == seen:
                await asyncio.sleep(EVERY)
                continue
            now = await self._settled(files, now)
            self._tell(status="checking")
            try:
                now |= await self._check_when_ready(source)
                self._tell(status="watching", problem=None, gone=False)
            except Exception as exc:  # noqa: BLE001
                gone = not await asyncio.to_thread(source.exists)
                self._tell(status="watching", problem=str(exc) or type(exc).__name__, gone=gone)
            files = await asyncio.to_thread(self._files, source)
            fresh = await asyncio.to_thread(stamp, files)
            # A save during the check differs from the copy that was checked.
            seen = {path: now.get(path, fresh[path]) for path in files}

    @property
    def _limits(self) -> Path:
        return self.engine.root / FILE

    def _files(self, source: Path) -> list[Path]:
        return [*watched_files(source), self._limits]

    def _source(self) -> Path:
        from ...ingest.kicad_files import locate

        if self.path.suffix == ".json":
            return self.path
        found = locate(self.path)
        if found is None:
            raise ValueError(f"{self.path.name} holds no design")
        return found.source

    async def _settled(self, files: list[Path], now):
        """Wait until nothing was written for a moment."""
        since = time.monotonic()
        while time.monotonic() - since < QUIET:
            await asyncio.sleep(EVERY / 2)
            later = await asyncio.to_thread(stamp, files)
            if later != now:
                now, since = later, time.monotonic()
        return now

    async def _check_when_ready(self, source: Path) -> Stamp:
        """Check a complete copy, and return the state of the files that it was made from."""
        until = time.monotonic() + GIVE_UP
        while True:
            try:
                taken, news = await asyncio.to_thread(self._check, source)
                break
            except _NotReady as exc:
                if time.monotonic() > until:
                    raise ValueError(str(exc)) from None
                await asyncio.sleep(AGAIN)
        limits = await asyncio.to_thread(stamp, [self._limits])
        done, saved = time.time(), last_saved(taken | limits)
        if news is not None:
            seconds = round(done - saved, 2) if self.state.checks else None
            news |= {"checks": self.state.checks + 1, "seconds": seconds}
        self._tell(**news or {}, saved=saved, checked=done)
        return taken

    def _check(self, source: Path) -> tuple[Stamp, dict | None]:
        """The news since the save before, or None if the files hold the same as then."""
        with tempfile.TemporaryDirectory(prefix="freppy-watch-") as temp:
            copy, taken, why = copy_to(source, Path(temp).resolve())
            if why:
                raise _NotReady(why)
            now = load_file(self.engine, copy, source.name)
            digest = digest_of(self.engine, now)
            if self._before and digest and digest == self._before[2]:
                return taken, None
            findings, missing = kept_findings(self.engine, now)
        if self._before is None:
            news = {"findings": FindingChanges(same=findings), "summary": "", "changes": []}
        else:
            old, before, _ = self._before
            found, comparer = compare(old.design, now.design, old.settings, now.settings)
            changes = [change_line(c)[:300] for c in found.changes]
            news = {
                "findings": compare_findings(before, findings, comparer),
                "summary": headline(found),
                "changes": changes[:MOST_CHANGES],
            }
        news["findings"].not_run = missing
        self._before = now, findings, digest
        return taken, news


class Watches:
    """The designs that this server follows, each once however many pages show it."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.known: dict[str, Watch] = {}

    def get(self, design_path: str) -> Watch | None:
        found = self._found(design_path)
        with contextlib.suppress(ValueError):
            if watch := found.get(self._key(design_path)):
                return watch
        return next(iter(found.values()), None)

    def named(self, text: str) -> str | None:
        """The one watched design that these words of a user fit, also if it is gone."""
        wanted = text.strip().strip("/").lower()
        names = [w.state.design_path for w in self.known.values()]
        exact = [n for n in names if n == text]
        near = [n for n in names if wanted in (Path(n.lower()).stem, *Path(n.lower()).parts)]
        hits = exact or [n for n in names if n.lower() == wanted] or near
        return hits[0] if len(set(hits)) == 1 else None

    def _key(self, design_path: str) -> str:
        return str(self.engine.resolve_design(design_path))

    def _found(self, design_path: str) -> dict[str, Watch]:
        """What was started under this name; the file itself may be gone or be another one now."""
        name = os.path.normpath(self.engine.root / design_path)
        found = {
            key: watch
            for key, watch in self.known.items()
            if name in (key, os.path.normpath(self.engine.root / watch.state.design_path))
        }
        if found:
            return found
        key = self._key(design_path)
        return {key: self.known[key]} if key in self.known else {}

    def start(self, design_path: str) -> Watch:
        key = self._key(design_path)
        if (known := self.known.get(key)) and known.active:
            return known
        if sum(w.active for w in self.known.values()) >= MOST:
            names = ", ".join(
                w.state.design_path + " (gone)" * w.state.gone
                for w in self.known.values()
                if w.active
            )
            raise Conflict(f"freppy watches {MOST} designs already; switch one off first: {names}")
        watch = self.known[key] = Watch(self.engine, Path(key), design_path)
        watch.start()
        return watch

    async def stop(self, design_path: str) -> None:
        for key, watch in self._found(design_path).items():
            self.known.pop(key, None)
            await watch.stop()


_all: WeakKeyDictionary[Engine, Watches] = WeakKeyDictionary()


def watches(engine: Engine) -> Watches:
    if engine not in _all:
        _all[engine] = Watches(engine)
    return _all[engine]
