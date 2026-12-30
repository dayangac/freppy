from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import os
import re
import secrets
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from ...author.edge import told
from ...engine import Conflict, NotFound
from ...engine.builds import _copper_layers
from ...engine.modules import supported
from ...export.source import board_path
from ...models import Build, Candidate, Design, Machine
from ..edit.desk import MACHINE
from ..edit.desk import Desk as EditDesk
from ..source import Source, load_source
from .model import SECONDS, Case, Offer, Report

if TYPE_CHECKING:
    from ...engine import Engine

KEEP = 20
# What the last change may take once the time is over.
GRACE = 20
_ID = re.compile(r"[0-9a-f]{16}")
_OFFER = re.compile(r"way-t\d{1,6}")


class Job(BaseModel):
    id: str
    source: Source
    machine: str = ""
    seconds: float = SECONDS
    print: str = ""
    began: float = 0
    state: Literal["running", "done", "failed", "stopped"] = "running"
    error: str = ""
    report: Report = Report()
    # The version or the copy that was made of each offer.
    builds: dict[str, str] = {}
    copies: dict[str, str] = {}


class Desk:
    """Asks why a board failed, one question per process and folder."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.folder: Path = engine.root / ".freppy" / "why"
        self.jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._turn = asyncio.Semaphore(1)

    def layout_of(self, build_id: str) -> str | None:
        """The layout of a build that came nearest, of those whose drawing was kept."""
        builds = self.engine.builds
        build = builds.get(build_id)
        order = [build.best] if build.best else []
        ranked = sorted(build.candidates, key=lambda c: (not c.legal, c.metrics.get("unrouted", 1e6)))
        for candidate_id in [*order, *(c.id for c in ranked)]:
            with contextlib.suppress(NotFound):
                builds.design(build_id, candidate_id)
                return candidate_id
        return None

    async def case(
        self, source: Source | None, build_id: str | None, machine: str, seconds: float
    ) -> tuple[Case, str]:
        """The case, and a mark that changes whenever the board does."""
        if build_id is not None:
            return await asyncio.to_thread(self._build_case, build_id, None, seconds)
        if source.build_id is not None:
            return await asyncio.to_thread(
                self._build_case, source.build_id, source.candidate_id, seconds
            )
        design = await load_source(self.engine, source)
        if design.board is None or board_path(design) is None:
            raise ValueError("this design has no KiCad board to look at")
        modules = self.engine.modules
        used = modules.get_machine(machine or MACHINE)
        # A one-sided board names both outer layers too, so an empty side does not count.
        if used.max_layers > 1 or _copper_layers(design.board) > 1:
            used = EditDesk(self.engine)._layered(used, design)
        case = Case(kind="board", root=str(self.engine.root.resolve()), design=design, machine=used,
                    more=self._more(used), seconds=seconds)  # fmt: skip
        return case, _mark(design)

    def _more(self, machine: Machine) -> Machine | None:
        layers = {1: 2, 2: 4}.get(machine.max_layers)
        try:
            return self.engine.modules.with_layers(machine, layers) if layers else None
        except ValueError:
            return None

    def _build_case(self, build_id: str, candidate_id: str | None, seconds: float) -> tuple[Case, str]:
        builds = self.engine.builds
        build: Build = builds.get(build_id)
        if build.status.value in ("queued", "running"):
            raise Conflict("the build has not ended yet")
        chosen = candidate_id or self.layout_of(build_id)
        design: Design | None = None
        if chosen:
            with contextlib.suppress(NotFound):
                design = builds.design(build_id, chosen)
        one = next((c for c in build.candidates if c.id == chosen), None)
        one = one or next(iter(build.candidates), None)
        machine = builds.machine_of(build_id, design)
        edge = build.config.outline or builds.edge(build_id)
        case = Case(
            kind="build", root=str(self.engine.root.resolve()), design=design, machine=machine,
            more=self._more(machine), plan=builds._store(build_id).load_plan(),
            note=one.note if one else "", findings=one.findings if one else [],
            reasons=[build.error] if build.error else build.reasons,
            asked_edge=told(edge) if edge and edge.shape != "fit" else "",
            asked=build.config.outline, asked_layers=build.config.layers, seconds=seconds,
        )  # fmt: skip
        if case.plan and "plan" not in case.plan:
            case.plan = None
        return case, f"{chosen}"

    async def start(
        self, source: Source | None = None, *, build_id: str | None = None, machine: str = "",
        seconds: float = SECONDS,
    ) -> Job:  # fmt: skip
        case, mark = await self.case(source, build_id, machine, seconds)
        if source is None:
            source = Source(build_id=build_id, candidate_id=self.layout_of(build_id) or "none")
        for old in list(self.jobs.values()):
            if old.source == source and old.state == "running":
                return old
        job = Job(id=secrets.token_hex(8), source=source, machine=machine, seconds=seconds,
                  print=mark, began=time.time())  # fmt: skip
        place = self.folder / job.id
        place.mkdir(parents=True)
        (place / "case.json").write_text(case.model_dump_json(), encoding="utf-8")
        self.jobs[job.id] = job
        self._save(job)
        self._tasks[job.id] = asyncio.create_task(self._run(job, place))
        return job

    async def _run(self, job: Job, place: Path) -> None:
        process = None
        try:
            async with self._turn:
                job.began = time.time()
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", f"{__package__}.worker", str(place),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
                )  # fmt: skip
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(process.wait(), job.seconds + GRACE)
            self._read(job)
            if job.report.done or job.report.causes:
                job.state = "done"
            else:
                job.state, said = "failed", place / "error.txt"
                job.error = said.read_text(encoding="utf-8")[:600] if said.is_file() else (
                    "The search ended without a result")  # fmt: skip
        except asyncio.CancelledError:
            self._read(job)
            job.state = "stopped"
        except Exception as exc:  # noqa: BLE001
            job.state, job.error = "failed", str(exc)[:600]
        finally:
            if process:
                # Also what the worker left behind, such as a KiCad that still runs.
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            self._save(job)
            self._tasks.pop(job.id, None)
            self._prune()

    def _read(self, job: Job) -> None:
        with contextlib.suppress(OSError, ValueError):
            path = self.folder / job.id / "report.json"
            job.report = Report.model_validate_json(path.read_bytes())

    def _save(self, job: Job) -> None:
        with contextlib.suppress(OSError):
            (self.folder / job.id / "job.json").write_text(
                job.model_dump_json(exclude={"report"}), encoding="utf-8"
            )

    def _prune(self) -> None:
        found = sorted(self.folder.glob("[0-9a-f]" * 16), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in found[KEEP:]:
            if path.name not in self._tasks:
                self.jobs.pop(path.name, None)
                shutil.rmtree(path, ignore_errors=True)

    def get(self, job_id: str) -> Job:
        if job := self.jobs.get(job_id):
            if job.state == "running":
                self._read(job)
            return job
        place = self.folder / job_id
        if not _ID.fullmatch(job_id) or not (place / "job.json").is_file():
            raise NotFound("this answer is gone; ask again")
        job = Job.model_validate_json((place / "job.json").read_bytes())
        self._read(job)
        if job.state == "running":
            job.state = "stopped"
        self.jobs[job_id] = job
        return job

    async def wait(self, job_id: str) -> Job:
        if task := self._tasks.get(job_id):
            await asyncio.wait([task])
        return self.get(job_id)

    async def stop(self, job_id: str) -> Job:
        job = self.get(job_id)
        if task := self._tasks.get(job_id):
            task.cancel()
            await asyncio.wait([task])
            # A task that is cancelled before its first step never runs its own ending.
            if job.state == "running":
                job.state = "stopped"
                self._tasks.pop(job_id, None)
                self._save(job)
        return job

    async def latest(self, source: Source) -> Job | None:
        """The newest answer about this board, if the board is still the same."""
        found = []
        for path in self.folder.glob("[0-9a-f]" * 16):
            with contextlib.suppress(NotFound, ValueError, OSError):
                job = self.get(path.name)
                if job.source == source and job.state in ("running", "done"):
                    found.append(job)
        job = max(found, key=lambda j: j.began, default=None)
        if job and source.build_id is None:
            design = await load_source(self.engine, source)
            return job if job.print == _mark(design) else None
        return job

    def _made(self, job: Job, offer_id: str) -> tuple[Offer, Candidate]:
        offer = next((o for o in job.report.offers if o.id == offer_id), None)
        path = self.folder / job.id / f"{offer_id}.json.gz"
        if offer is None or not _OFFER.fullmatch(offer_id) or not path.is_file():
            raise NotFound("there is no such offer; ask again")
        return offer, Candidate.model_validate_json(gzip.decompress(path.read_bytes()))

    def drawing(self, job_id: str, offer_id: str) -> Design:
        return self._made(self.get(job_id), offer_id)[1].design

    async def take(self, job_id: str, offer_id: str) -> Job:
        """Make the chosen change a new version, or a copy beside a board of the user."""
        job = self.get(job_id)
        if offer_id in job.builds or offer_id in job.copies:
            return job
        offer, made = await asyncio.to_thread(self._made, job, offer_id)
        if job.source.build_id is None:
            job.copies[offer_id] = await self._copy(job, offer, made)
        else:
            adopt = self.engine.builds.adopt
            made.note = f"{made.note or 'layout'}, {offer.title}"[:300]
            made.parent = job.source.candidate_id
            changes = {k: v for k, v in (("outline", offer.outline), ("layers", offer.layers)) if v}
            job.builds[offer_id] = adopt(job.source.build_id, made, **supported(adopt, **changes)).id
        self._save(job)
        return job

    async def _copy(self, job: Job, offer: Offer, made: Candidate) -> str:
        design, files = await EditDesk(self.engine)._read(job.source)
        if _mark(design) != job.print:
            raise Conflict("The board file has changed since; ask again")

        def work() -> dict[str, Any]:
            from ..edit.save import _before, _errors, _key, kicad_fill, save_copy
            from .boards import Change, OwnBoard, with_state
            from .hunt import toolkit_of

            case = Case.model_validate_json((self.folder / job.id / "case.json").read_bytes())
            own = OwnBoard(design, case.machine, case.more, toolkit_of(self.engine.modules))
            ctx = own.context(Change("take", offer.way, layers=offer.layers))
            own.session.about = {"files": files}
            session = with_state(own.session, made.design, ctx)
            if session.state().stale:
                fill = kicad_fill(self.engine, session)
                known = {_key(f) for f in _errors(fill(session.state(0).design)[1])}
                session.before = _before(self.engine, session) | known
                session.refill(fill)
            return save_copy(self.engine, session)

        saved = await asyncio.to_thread(work)
        return saved["path"]


def _mark(design: Design) -> str:
    return hashlib.sha256(design.model_dump_json().encode()).hexdigest()


def desk_for(engine: Engine) -> Desk:
    """The one desk of an engine, shared by the page and the chat."""
    found = getattr(engine, "_why_desk", None)
    if found is None:
        found = engine._why_desk = Desk(engine)
    return found


def dump(job: Job) -> dict[str, Any]:
    return job.model_dump(mode="json", exclude={"print"}) | {"now": time.time()}
