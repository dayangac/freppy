from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from ..models import Event, Run, RunStatus, StageName
from .errors import Conflict, NotFound
from .fills import swap

RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def new_run_id() -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"


def write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def digest(*values: Any) -> str:
    text = json.dumps(values, sort_keys=True, default=_plain, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


class Snapshot(BaseModel):
    stage: StageName
    status: RunStatus
    input_hash: str
    summary: str = ""
    seconds: float = 0
    cut_short_at: float | None = None
    cut_short_by: list[int | None] | None = None
    output: Any = None


class State(BaseModel):
    """Engine bookkeeping that has no place in the shared Run model."""

    stage_notes: dict[StageName, str] = {}
    dismissals: dict[str, str] = {}
    decisions: dict[str, bool] = {}
    proposals: dict[str, Any] = {}
    facts_notes: list[str] = []
    unchecked: list[str] = []
    early_checks: list[Any] = []
    sheet_claims: list[Any] = []
    stop: str = ""


class RunStore:
    def __init__(self, runs: Path, run_id: str) -> None:
        if not RUN_ID.fullmatch(run_id):
            raise NotFound(f"no such run: {run_id}")
        self.dir = runs / run_id
        self._lock_fd: int | None = None

    def exists(self) -> bool:
        return (self.dir / "run.json").is_file()

    def load_run(self, *, full: bool = True) -> Run:
        try:
            return Run.model_validate_json((self.dir / "run.json").read_bytes())
        except FileNotFoundError:
            raise NotFound(f"no such run: {self.dir.name}") from None

    def save_run(self, run: Run) -> None:
        write_atomic(self.dir / "run.json", run.model_dump_json(indent=1))

    def load_state(self) -> State:
        path = self.dir / "state.json"
        return State.model_validate_json(path.read_bytes()) if path.exists() else State()

    def save_state(self, state: State) -> None:
        write_atomic(self.dir / "state.json", state.model_dump_json(indent=1))

    def load_snapshot(self, stage: StageName, *, fills: bool = True) -> Snapshot | None:
        """A saved stage; without `fills`, the zones in it come back unfilled."""

        def read(filled: dict) -> dict:
            if not fills or set(filled) != {"file"}:
                return filled if fills else {}
            return json.loads((self.dir / "fills" / f"{filled['file']}.json").read_bytes())

        try:
            snap = Snapshot.model_validate_json((self.dir / f"{stage}.json").read_bytes())
            snap.output = swap(snap.output, read)
        except (FileNotFoundError, ValidationError):
            return None
        return snap

    def _put_fill(self, filled: dict) -> dict:
        text = json.dumps(filled)
        name = hashlib.sha256(text.encode()).hexdigest()
        path = self.dir / "fills" / f"{name}.json"
        if not path.exists():
            path.parent.mkdir(exist_ok=True)
            write_atomic(path, text)
        return {"file": name}

    def save_snapshot(self, snap: Snapshot) -> None:
        snap = snap.model_copy(update={"output": swap(snap.output, self._put_fill)})
        write_atomic(self.dir / f"{snap.stage}.json", snap.model_dump_json(indent=1))

    def drop_partial(self, stage: StageName) -> None:
        snap = self.load_snapshot(stage, fills=False)
        if snap and snap.status != RunStatus.passed:
            (self.dir / f"{stage}.json").unlink()

    def read_events(self) -> list[Event]:
        """Events up to the first unreadable line, which can only be a torn final write."""
        try:
            raw = (self.dir / "events.jsonl").read_bytes()
        except FileNotFoundError:
            return []
        events = []
        for line in raw.split(b"\n")[:-1]:
            try:
                events.append(Event.model_validate_json(line))
            except ValidationError:
                break
        return events

    def repair_events(self) -> list[Event]:
        events = self.read_events()
        text = "".join(e.model_dump_json() + "\n" for e in events)
        path = self.dir / "events.jsonl"
        if path.exists() and path.stat().st_size != len(text.encode()):
            write_atomic(path, text)
        return events

    def append_event(self, event: Event) -> None:
        with (self.dir / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")

    def lock(self) -> None:
        fd = os.open(self.dir / "lock", os.O_CREAT | os.O_RDWR, 0o600)
        # A locked() probe elsewhere can hold the lock for an instant.
        for _ in range(5):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._lock_fd = fd
                return
            except BlockingIOError:
                time.sleep(0.01)
        os.close(fd)
        raise Conflict("run is active in another process")

    def unlock(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def locked(self) -> bool:
        """True while any process, this one included, is executing the run."""
        try:
            fd = os.open(self.dir / "lock", os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False
