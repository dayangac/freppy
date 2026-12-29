from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import sys
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from ...engine import Conflict, NotFound
from ...models import Candidate
from ..edit.clean import rated
from ..edit.desk import Desk as EditDesk
from ..edit.save import _unfinished
from ..edit.session import Session
from ..source import Source
from .board import SUFFIXES, open_board
from .model import Options, Report
from .origin import fetch, fingerprint, limits_of, own_board
from .run import look

if TYPE_CHECKING:
    from ...engine import Engine

KEEP = 20
CHANGED = "The board file has changed since this preview; make a new one"
_ID = re.compile(r"[0-9a-f]{16}")


class Job(BaseModel):
    """One preview. `copy_path` or `build_id` is set once the user has taken it over."""

    id: str
    source: Source
    options: Options
    # What the board was when the preview began.
    print: str = ""
    state: Literal["waiting", "running", "done", "failed", "stopped"] = "waiting"
    lines: list[str] = []
    error: str = ""
    report: Report | None = None
    copy_path: str = ""
    build_id: str = ""


class Desk:
    """Makes previews one after the other, each in its own process and folder."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.folder = engine.root / ".freppy" / "finish"
        self.jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._turn = asyncio.Semaphore(1)

    async def look(self, source: Source) -> Report:
        """What is open on the board. The answer is kept as long as the files stay the same."""
        place = self.folder / f"look-{secrets.token_hex(8)}"
        try:
            board = await fetch(self.engine, source, place / "in")
            limits = await asyncio.to_thread(limits_of, self.engine, source)
            digest = hashlib.sha256(b"2" + limits.model_dump_json().encode())
            for suffix in SUFFIXES:
                if (file := board.with_suffix(suffix)).is_file():
                    digest.update(suffix.encode() + file.read_bytes())
            kept = self.folder / "looks" / f"{digest.hexdigest()[:32]}.json"
            if kept.is_file():
                return Report.model_validate_json(kept.read_bytes())
            found = await asyncio.to_thread(look, board, place / "work", None, limits)
            kept.parent.mkdir(exist_ok=True)
            kept.write_text(found.model_dump_json(), encoding="utf-8")
            self._prune(kept.parent, "*.json")
            return found
        finally:
            shutil.rmtree(place, ignore_errors=True)

    async def start(self, source: Source, options: Options) -> Job:
        if not (options.routes or options.vias or options.texts):
            raise ValueError("Choose at least one of routes, ground vias and texts")
        now = await asyncio.to_thread(fingerprint, self.engine, source)
        for old in list(self.jobs.values()):
            if old.source == source and old.state in ("waiting", "running"):
                if old.print == now:
                    raise Conflict("this board is being finished already")
                await self.stop(old.id)
        job = Job(id=secrets.token_hex(8), source=source, options=options, print=now)
        place = self.folder / job.id
        try:
            board = await fetch(self.engine, source, place / "in")
            limits = await asyncio.to_thread(limits_of, self.engine, source)
        except BaseException:
            shutil.rmtree(place, ignore_errors=True)
            raise
        (place / "options.json").write_text(options.model_dump_json(), encoding="utf-8")
        (place / "limits.json").write_text(limits.model_dump_json(), encoding="utf-8")
        self.jobs[job.id] = job
        self._save(job)
        self._tasks[job.id] = asyncio.create_task(self._run(job, place, board))
        return job

    async def _run(self, job: Job, place: Path, board: Path) -> None:
        process = None
        try:
            async with self._turn:
                job.state = "running"
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", f"{__package__}.worker", str(place), str(board),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
                )  # fmt: skip
                async for line in process.stdout:
                    job.lines.append(line.decode("utf-8", errors="replace").strip()[:200])
                await process.wait()
            if (place / "report.json").is_file():
                job.report = Report.model_validate_json((place / "report.json").read_bytes())
                job.state = "done"
            else:
                job.state = "failed"
                said = place / "error.txt"
                job.error = said.read_text(encoding="utf-8")[:600] if said.is_file() else (
                    "The work ended without a result")  # fmt: skip
        except asyncio.CancelledError:
            job.state = "stopped"
        except Exception as exc:  # noqa: BLE001
            job.state, job.error = "failed", str(exc)[:600]
        finally:
            if process and process.returncode is None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            self._save(job)
            self._tasks.pop(job.id, None)
            self._prune(self.folder, "[0-9a-f]" * 16)

    def _save(self, job: Job) -> None:
        with contextlib.suppress(OSError):
            place = self.folder / job.id / "job.json"
            place.write_text(job.model_dump_json(exclude={"report"}), encoding="utf-8")

    def _prune(self, folder: Path, pattern: str) -> None:
        old = sorted(folder.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]
        for path in old:
            if path.name in self._tasks:
                continue
            self.jobs.pop(path.name, None)
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)

    def get(self, job_id: str) -> Job:
        if job := self.jobs.get(job_id):
            return job
        place = self.folder / job_id
        if not _ID.fullmatch(job_id) or not (place / "job.json").is_file():
            raise NotFound("this preview is gone; make it again")
        job = Job.model_validate_json((place / "job.json").read_bytes())
        if job.state in ("waiting", "running"):
            job.state = "stopped"
        if job.state == "done":
            job.report = Report.model_validate_json((place / "report.json").read_bytes())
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
            if job.state in ("waiting", "running"):
                job.state = "stopped"
                self._tasks.pop(job_id, None)
                self._save(job)
        return job

    def latest(self, source: Source) -> tuple[list[Job], Options | None]:
        """The previews of one board as it is now, newest first.

        If the newest was made of an older state of the board, its options come instead.
        """
        found = []
        for path in self.folder.glob("[0-9a-f]" * 16):
            with contextlib.suppress(NotFound, ValueError, OSError):
                began = (path / "options.json").stat().st_mtime_ns
                found.append((began, self.get(path.name)))
        found.sort(key=lambda row: row[0], reverse=True)
        jobs = [j for _, j in found if j.source == source and j.state in ("waiting", "running", "done")]
        now = fingerprint(self.engine, source)
        old = jobs[0].options if jobs and jobs[0].print != now else None
        return [j for j in jobs if j.print == now], old

    def _files(self, job_id: str) -> tuple[Job, str, dict[str, bytes]]:
        job = self.get(job_id)
        if job.report is None:
            raise Conflict("this preview is not ready")
        if job.print != fingerprint(self.engine, job.source):
            raise Conflict(CHANGED)
        board = Path(job.report.file).resolve()
        if not board.is_relative_to((self.folder / job.id).resolve()) or not board.is_file():
            raise NotFound("the files of this preview are gone; make it again")
        own = own_board(self.engine, job.source) if job.source.build_id is None else None
        stem = own.stem if own else "board"
        files = {
            f"{stem}{s}": board.with_suffix(s).read_bytes()
            for s in SUFFIXES
            if board.with_suffix(s).is_file()
        }
        return job, stem, files

    def pack(self, job_id: str) -> tuple[str, bytes]:
        _, stem, files = self._files(job_id)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zipped:
            for name, data in files.items():
                zipped.writestr(name, data)
        return f"{stem}-finished.zip", out.getvalue()

    def copy(self, job_id: str) -> Job:
        """Write the finished board into a new folder of the workspace. Nothing is overwritten."""
        job, stem, files = self._files(job_id)
        root = self.engine.root.resolve()
        if job.copy_path and (root / job.copy_path).is_file():
            return job
        own = own_board(self.engine, job.source)
        home = own.parent.resolve() if own else root
        if not home.is_relative_to(root) or ".freppy" in home.relative_to(root).parts:
            home = root
        target = write_new(home, f"{stem}-finished", files)
        job.copy_path = (target / f"{stem}.kicad_pcb").relative_to(root).as_posix()
        self._save(job)
        return job

    async def adopt(self, job_id: str) -> Job:
        """Store the finished board of a build as a new version of it. KiCad judges it there."""
        job = self.get(job_id)
        if job.build_id:
            return job
        if job.source.build_id is None:
            raise Conflict("only a board that freppy built can get a new version")
        made = await asyncio.to_thread(self._candidate, job)
        job.build_id = self.engine.builds.adopt(job.source.build_id, made).id
        self._save(job)
        return job

    def _candidate(self, job: Job) -> Candidate:
        report = self._files(job.id)[0].report
        builds, source = self.engine.builds, job.source
        if report.left:
            raise Conflict(f"{len(report.left)} connections are still open")
        design = builds.design(source.build_id, source.candidate_id)
        now = open_board(Path(report.file)).board
        copper = {"tracks": now.tracks, "vias": now.vias, "zones": now.zones}
        design = design.model_copy(
            update={"board": design.board.model_copy(update=copper), "source": ""}
        )
        # The same judge as for a board that was edited by hand: KiCad knows no currents.
        session = Session(design, EditDesk(self.engine)._context(source, design))
        if not session.verdict.finished:
            raise Conflict(_unfinished(session))
        points, metrics = rated(session.state(), session.ctx)
        return Candidate(
            id="finished", parent=source.candidate_id, design=design, legal=True, step="done",
            score=points, metrics=metrics, findings=session.verdict.findings,
            note="finished by freppy finish",
        )  # fmt: skip


def write_new(home: Path, name: str, files: dict[str, bytes]) -> Path:
    for n in range(1, 1000):
        folder = home / (name if n == 1 else f"{name}-{n}")
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        for file, data in files.items():
            (folder / file).write_bytes(data)
        return folder
    raise Conflict("there are too many copies of this board already")


def desk_for(engine: Engine) -> Desk:
    """The one desk of an engine, shared by the page and the chat."""
    found = getattr(engine, "_finish_desk", None)
    if found is None:
        found = engine._finish_desk = Desk(engine)
    return found


def dump(job: Job) -> dict:
    return json.loads(job.model_dump_json(exclude={"report": {"file"}}))
