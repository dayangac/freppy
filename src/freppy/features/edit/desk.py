from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...author.saved import read_plan
from ...engine import NotFound
from ...export.source import board_path
from ...ingest.kicad_files import locate
from ...models import Design, Machine
from ..source import Source, load_source
from .context import Context, gaps_in_file, gaps_of
from .origin import fingerprint, has_changed, keep_files
from .perform import Refused, is_hole
from .session import Session

if TYPE_CHECKING:
    from ...engine import Engine

MACHINE = "jlcpcb-2layer"
MOST_OPEN = 12


def session_id(source: Source) -> str:
    text = source.model_dump_json(exclude_none=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Desk:
    """The boards that are being edited, kept in the workspace so they outlive the server."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.root: Path = engine.root / ".freppy" / "edit"
        self._open: dict[str, Session] = {}
        self._guard = threading.RLock()

    async def open(self, source: Source, *, fresh: bool = False) -> tuple[str, Session]:
        sid = session_id(source)
        if not fresh:
            try:
                session = await asyncio.to_thread(self.get, sid)
                # Without edits nothing is lost by reading the new file.
                if session.entries or not await asyncio.to_thread(has_changed, session):
                    return sid, session
            except NotFound:
                pass
        design, files = await self._read(source)
        return sid, await asyncio.to_thread(self._begin, sid, source, design, files)

    async def _read(self, source: Source) -> tuple[Design, str | None]:
        """The design, and the fingerprint of the very file it was read from."""
        for _ in range(3):
            before = await asyncio.to_thread(self._marked, source)
            design = await load_source(self.engine, source)
            board = board_path(design)
            if board is None or not board.is_file():
                return design, None
            files = await asyncio.to_thread(fingerprint, board)
            if before in (None, files):
                return design, files
        raise Refused("The board file is being written right now; try again")

    def _marked(self, source: Source) -> str | None:
        if source.design_path is None:
            return None
        project = locate(self.engine.resolve_design(source.design_path))
        return fingerprint(project.board) if project and project.board else None

    def get(self, sid: str) -> Session:
        with self._guard:
            if sid in self._open:
                self._open[sid] = self._open.pop(sid)
                return self._open[sid]
            if len(sid) != 16 or not all(c in "0123456789abcdef" for c in sid):
                raise NotFound("no such edit session")
            folder = self.root / sid
            try:
                about = json.loads((folder / "about.json").read_bytes())
                base = Design.model_validate_json(gzip.decompress((folder / "base.json.gz").read_bytes()))
                source = Source.model_validate(about["source"])
            except (OSError, ValueError, KeyError):
                raise NotFound("no such edit session") from None
            session = Session(base, self._context(source, base), folder)
            session.about = about
            session.resume()
            return self._keep(sid, session)

    def source(self, sid: str) -> Source:
        return Source.model_validate(json.loads((self.root / sid / "about.json").read_bytes())["source"])

    def _begin(self, sid: str, source: Source, design: Design, files: str | None) -> Session:
        with self._guard:
            session = Session(design, self._context(source, design), self.root / sid)
            session.begin({"source": source.model_dump(exclude_none=True), "files": files})
            if files:
                keep_files(board_path(design), session.folder / "origin")
            return self._keep(sid, session)

    def _keep(self, sid: str, session: Session) -> Session:
        self._open[sid] = session
        while len(self._open) > MOST_OPEN:
            del self._open[next(iter(self._open))]
        return session

    def _context(self, source: Source, design: Design) -> Context:
        modules = self.engine.modules
        if source.build_id is None:
            machine = self._layered(modules.get_machine(MACHINE), design)
            return Context(machine, "design", asked=gaps_in_file(design))
        builds = self.engine.builds
        run = builds.get(source.build_id)
        machine = builds.machine_of(source.build_id, design)
        plan = idea = None
        if saved := builds._store(source.build_id).load_plan():
            read = read_plan(saved, machine)
            note = next((c.note for c in run.candidates if c.id == source.candidate_id), "") or ""
            plan = read.plan
            idea = next((i for i in read.ideas if note.startswith(i.name)), None)
        return Context(machine, "build", plan, idea, {} if plan else gaps_of(design))

    def _layered(self, machine: Machine, design: Design) -> Machine:
        layers = sum(name.endswith(".Cu") for name in design.board.layers) if design.board else 2
        if layers <= machine.max_layers:
            return machine
        try:
            return self.engine.modules.with_layers(machine, layers)
        except ValueError as exc:
            raise Refused(f"This board cannot be edited: {exc}") from None


def picture(sid: str, session: Session) -> dict[str, Any]:
    """Everything the page draws."""
    with session.lock:
        state, verdict = session.state(), session.quick
        return {
            "id": sid, "at": session.at, "steps": [e.says for e in session.entries],
            "design": state.design, "locked": sorted(state.locked), "open": sorted(state.open),
            "holes": [r for r in state.frames if is_hole(state, r)],
            "bodies": {r: f.box_at(state.place(r)) for r, f in state.frames.items()},
            "finished": verdict.finished, "stale": verdict.stale, "changed": has_changed(session),
            "checking": not verdict.whole, "judged_ms": verdict.ms, "rules": bool(session.wishes),
            "one_sided": session.ctx.machine.max_layers == 1,
            "findings": [f.model_dump() | {"known": session.is_known(f)} for f in verdict.findings],
            "links": [{"net": n, "a": a, "b": b} for n, a, b in verdict.missing],
        }  # fmt: skip
