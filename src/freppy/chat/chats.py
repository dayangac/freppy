from __future__ import annotations

import asyncio
import contextlib
import math
import re
import shutil
import time
from collections.abc import AsyncIterator
from typing import Any

from ..engine import TERMINAL, Conflict, Engine, NotFound
from ..engine.modules import check_model
from ..engine.store import RUN_ID, new_run_id
from ..models import Build, Chat, ChatAction, ChatConfig, ChatEvent, Run
from . import describe
from .agent import Agent
from .pointed import Pointed, path_of
from .session import Session, clean, spent, title_from, unfinished
from .store import ChatStore

MAX_MESSAGE = 8000
# Another process, such as a terminal, may write to the same chat.
POLL_SECONDS = 1.0
STOP_SECONDS = 2.0


class Chats:
    """All chats of a workspace. Only the event loop thread may use it."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.dir = engine.root / ".freppy" / "chats"
        self._live: dict[str, Agent] = {}
        self._signals: dict[str, asyncio.Event] = {}
        self._closing = False

    def _store(self, chat_id: str) -> ChatStore:
        store = ChatStore(self.dir, chat_id)
        if not store.exists():
            raise NotFound(f"no such chat: {chat_id}")
        return store

    def _notify(self, chat_id: str) -> None:
        if signal := self._signals.pop(chat_id, None):
            signal.set()

    @contextlib.contextmanager
    def _writing(self, chat_id: str):
        """The session of a chat: the one at work, or one opened for this change."""
        if agent := self._live.get(chat_id):
            yield agent.session
            return
        store = self._store(chat_id)
        store.lock()
        try:
            session = Session(self.engine, store, lambda: self._notify(chat_id))
            if unfinished(session.chat):
                session.interrupt()
            yield session
        finally:
            store.unlock()

    def _check(self, config: ChatConfig) -> None:
        if not math.isfinite(config.max_cost_usd) or config.max_cost_usd < 0:
            raise ValueError("max_cost_usd must be zero or more")
        check_model(config.model)
        self.engine.modules.make_worker(config)
        self.engine.builds.check_shape(config)

    def _design(self, design_path: str | None) -> str | None:
        if design_path is None:
            return None
        path = self.engine.resolve_design(design_path)
        return path.relative_to(self.engine.root).as_posix()

    def create(
        self,
        config: ChatConfig | None = None,
        design_path: str | None = None,
        *,
        run_id: str | None = None,
        build_id: str | None = None,
    ) -> Chat:
        """A new chat, on request about a check or a build that already ended."""
        config = self.engine.modules.settle(config or ChatConfig())
        self._check(config)
        if run_id and build_id:
            raise ValueError("a chat can start from a run or from a build, not from both")
        job = None
        if run_id or build_id:
            job = self.engine.get(run_id) if run_id else self.engine.builds.get(build_id)
            if job.status not in TERMINAL:
                raise Conflict("it has not ended yet; a chat can only start from a finished one")
            design_path = job.design_path if run_id else design_path
        now = time.time()
        chat = Chat(id=new_run_id(), created=now, updated=now, config=config,
                    design_path=self._design(design_path))  # fmt: skip
        store = ChatStore(self.dir, chat.id)
        store.dir.mkdir(parents=True)
        ignore = self.engine.root / ".freppy" / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n")
        store.save_head(chat)
        if job:
            with self._writing(chat.id) as session:
                self._adopt(session, job)
                return session.chat.model_copy(deep=True)
        return chat

    @staticmethod
    def _adopt(session: Session, job: Run | Build) -> None:
        """Begin with the outcome of an earlier job, whose cost is not this chat's."""
        check = isinstance(job, Run)
        session.state.before = {job.id: job.usage}
        session.state.focus = "check" if check else "build"
        session.store.save_state(session.state)
        outcome = describe.check_outcome(job) if check else describe.build_outcome(job)
        seconds = round(job.finished - job.created, 1) if job.finished else 0
        action = ChatAction(
            name="check_design" if check else "build_board",
            args={"design": job.design_path} if check else {"description": job.spec},
            status=job.status, summary=clean(outcome, 500), seconds=max(seconds, 0),
            run_id=job.id if check else None, build_id=None if check else job.id,
        )  # fmt: skip
        session.touch(**{"run_ids" if check else "build_ids": [job.id]})
        targets = describe.check_targets(job) if check else describe.build_targets(job)
        session.add("action", action=action, targets=targets)

    def _settled(self, chat_id: str) -> Chat:
        """The chat as it stands on disk; a turn whose process died is marked first."""
        store = self._store(chat_id)
        chat, _ = store.load()
        if unfinished(chat) and not store.locked():
            with contextlib.suppress(Conflict), self._writing(chat_id) as session:
                return session.chat.model_copy(deep=True)
        return chat

    def get(self, chat_id: str) -> Chat:
        if agent := self._live.get(chat_id):
            chat, state = agent.session.chat.model_copy(deep=True), agent.session.state
        else:
            chat = self._settled(chat_id)
            state = self._store(chat_id).load_state()
        # Its runs can be resumed from the page, outside of any turn.
        chat.usage = spent(self.engine, chat, state)
        return chat

    def listing(self) -> list[Chat]:
        found = []
        for folder in self.dir.iterdir() if self.dir.is_dir() else ():
            if not RUN_ID.fullmatch(folder.name):
                continue
            try:
                if agent := self._live.get(folder.name):
                    chat = agent.session.chat
                else:
                    chat = self._store(folder.name).head()
                    if chat.status != "idle":
                        chat = self._settled(folder.name)
            except (NotFound, ValueError):
                continue
            found.append(chat.model_copy(update={"items": []}))
        return sorted(found, key=lambda c: (c.updated, c.id), reverse=True)

    def update(self, chat_id: str, changes: dict[str, Any]) -> Chat:
        """Change title, config or design_path; anything not named stays."""
        if config := changes.get("config"):
            self._check(config)
        if "design_path" in changes:
            changes["design_path"] = self._design(changes["design_path"])
        if "title" in changes:
            changes["title"] = title_from(changes["title"] or "")
        if "config" in changes and config is None:
            raise ValueError("config must not be null")
        self._keep_for_job(chat_id, changes)
        with self._writing(chat_id) as session:
            if changes.get("design_path"):
                session.state.focus = "check"
                session.store.save_state(session.state)
            session.touch(**changes)
        return self.get(chat_id)

    def _keep_for_job(self, chat_id: str, changes: dict[str, Any]) -> None:
        """Refuse to change under a running job what it was started with."""
        agent = self._live.get(chat_id)
        if agent is None or not (running := agent.running()):
            return
        words = {"design_path": "design", "config": "settings"}
        for name, word in words.items():
            if name in changes and changes[name] != getattr(agent.chat, name):
                raise Conflict(
                    f"{running}. The {word} of this chat can change when it is over. "
                    "Wait for it, or stop it"
                )

    def delete(self, chat_id: str) -> None:
        if chat_id in self._live:
            raise Conflict("the chat is working; stop it first")
        store = self._store(chat_id)
        store.lock()
        try:
            shutil.rmtree(store.dir)
        finally:
            store.unlock()
        self._notify(chat_id)

    def _title(self, text: str) -> str:
        """A title from a message that names a design; other titles wait for a check or a build."""
        words = set(re.findall(r"[^\W_][\w-]*", text.lower()))
        named = any(d["name"].lower() in words for d in self.engine.designs())
        return title_from(text) if named else ""

    def send(
        self, chat_id: str, text: str, *, plan: str | None = None, about: Pointed | None = None
    ) -> Chat:
        """Take a message and answer it in the background of the current event loop.

        `plan` is the plan whose button was pressed; it is kept in memory for this turn only.
        `about` is what the user chose on the board.
        """
        text = clean(text, limit=MAX_MESSAGE + 1)
        if not text:
            raise ValueError("the message is empty")
        if len(text) > MAX_MESSAGE:
            raise ValueError(f"the message is over {MAX_MESSAGE} characters")
        if about:
            path_of(self.engine, about.source)
        if self._closing:
            raise Conflict("freppy is stopping")
        if agent := self._live.get(chat_id):
            if why := agent.refusal(plan):
                raise Conflict(why)
            agent.receive(text, about=about)
            return self.get(chat_id)
        loop = asyncio.get_running_loop()
        store = self._store(chat_id)
        store.lock()
        try:
            session = Session(self.engine, store, lambda: self._notify(chat_id))
            if unfinished(session.chat):
                session.interrupt()
            agent = Agent(self.engine, session)
            session.touch(status="working", title=session.chat.title or self._title(text))
            agent.receive(text, plan, about)
        except BaseException:
            store.unlock()
            raise
        self._live[chat_id] = agent
        agent.task = loop.create_task(self._work(chat_id, agent), name=f"chat {chat_id}")
        return self.get(chat_id)

    async def _work(self, chat_id: str, agent: Agent) -> None:
        try:
            await agent.run()
        finally:
            agent.session.store.unlock()
            self._live.pop(chat_id, None)
            self._notify(chat_id)

    async def stop(self, chat_id: str) -> Chat:
        """End the turn. A build still ranks the boards it has, so this may return before that."""
        agent = self._live.get(chat_id)
        if agent is None:
            with self._writing(chat_id) as session:
                if session.chat.status != "idle":
                    session.touch(status="idle")
            return self.get(chat_id)
        agent.stop()
        await asyncio.wait({agent.task}, timeout=STOP_SECONDS)
        return self.get(chat_id)

    async def wait(self, chat_id: str) -> Chat:
        if agent := self._live.get(chat_id):
            await asyncio.wait({agent.task})
        return self.get(chat_id)

    async def settled(self, chat_id: str) -> None:
        """Wait until the chat needs the user."""
        while (agent := self._live.get(chat_id)) and not agent.needs_user():
            await asyncio.sleep(0.05)

    async def shutdown(self) -> None:
        """Stop working and end every event stream. Call it before the engine's own shutdown."""
        self._closing = True
        await asyncio.sleep(0)
        tasks = {agent.task for agent in self._live.values()}
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)
        for chat_id in list(self._signals):
            self._notify(chat_id)

    async def subscribe(self, chat_id: str, after: int = 0) -> AsyncIterator[ChatEvent]:
        """Replay events after `after`, then follow the chat until it is deleted."""
        store, offset = self._store(chat_id), 0
        if chat_id not in self._live:
            self._settled(chat_id)
        while True:
            changed = self._signals.setdefault(chat_id, asyncio.Event())
            events, offset = store.tail(offset)
            for event in events:
                if event.seq > after:
                    yield event
            if events:
                continue
            if self._closing or not store.exists():
                return
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(POLL_SECONDS):
                    await changed.wait()
