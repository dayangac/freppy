from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from ..engine import Engine, NotFound
from ..models import Chat, ChatAction, ChatEvent, ChatItem, RunStatus, Target, Usage
from .store import ChatState, ChatStore

UNFINISHED = {RunStatus.queued, RunStatus.running, RunStatus.waiting}
MAX_TITLE = 60
INTERRUPTED = "freppy stopped before this answer was finished. Send a message to go on."


def clean(text: object, limit: int = 8000) -> str:
    """Text without control codes; line breaks and tabs stay."""
    found = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]+", " ", str(text)).strip()
    return found if len(found) <= limit else found[: limit - 3] + "..."


def title_from(text: str) -> str:
    line = " ".join(clean(text).split())
    if len(line) <= MAX_TITLE:
        return line
    cut = line[: MAX_TITLE - 3]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,;:.") + "..."


def add(a: Usage, b: Usage, sign: int = 1) -> Usage:
    return Usage(**{name: value + sign * getattr(b, name) for name, value in a})


def spent(engine: Engine, chat: Chat, state: ChatState) -> Usage:
    """The agent's own model calls and what its runs and builds have used since they joined."""
    total = state.own
    for jobs, ids in ((engine, chat.run_ids), (engine.builds, chat.build_ids)):
        for job_id in ids:
            try:
                used = jobs.get(job_id, full=False).usage
                total = add(total, add(used, state.before.get(job_id, Usage()), -1))
            except (NotFound, ValueError):
                continue
    return total


class Session:
    """A chat that this process may write to. Every change is an event on disk."""

    def __init__(self, engine: Engine, store: ChatStore, notify: Callable[[], None]) -> None:
        self.engine, self.store, self._notify = engine, store, notify
        self.chat, self._seq = store.load(repair=True)
        self.state: ChatState = store.load_state()

    def _emit(self, **what: Any) -> None:
        self._seq += 1
        now = time.time()
        self.chat.updated = now
        self.store.append(ChatEvent(seq=self._seq, ts=now, **what))
        self._notify()

    def put(self, item: ChatItem) -> ChatItem:
        """Add an item, or send a changed one again."""
        for i, old in enumerate(self.chat.items):
            if old.id == item.id:
                if old == item:
                    return item
                self.chat.items[i] = item.model_copy(deep=True)
                break
        else:
            self.chat.items.append(item.model_copy(deep=True))
        self._emit(item=item)
        return item

    def add(
        self,
        kind: str,
        text: str = "",
        *,
        action: ChatAction | None = None,
        options: list[str] | None = None,
        targets: list[Target] | None = None,
    ) -> ChatItem:
        number = max((int(i.id[1:]) for i in self.chat.items), default=0) + 1
        return self.put(
            ChatItem(
                id=f"i{number}",
                ts=time.time(),
                kind=kind,
                text=clean(text),
                action=action,
                options=options or [],
                targets=targets or [],
            )
        )

    def touch(self, **changes: Any) -> None:
        """Change the head of the chat, bring its usage up to date and announce both."""
        before = self.chat.model_copy(update={"items": [], "updated": 0})
        for name, value in changes.items():
            setattr(self.chat, name, value)
        self.chat.usage = spent(self.engine, self.chat, self.state)
        after = self.chat.model_copy(update={"items": [], "updated": 0})
        if after != before:
            self._emit(chat=after.model_copy(update={"updated": time.time()}))
        self.store.save_head(self.chat)

    def charge(self, usage: Usage) -> None:
        self.state.own = add(self.state.own, usage)
        self.store.save_state(self.state)
        self.touch()

    def interrupt(self) -> None:
        """Mark a turn that nobody is working on any more."""
        for item in list(self.chat.items):
            if item.action and item.action.status in UNFINISHED:
                action = item.action.model_copy(
                    update={"status": RunStatus.error, "summary": "Interrupted, not finished"}
                )
                self.put(item.model_copy(update={"action": action}))
        self.add("error", INTERRUPTED)
        self.touch(status="idle")


def unfinished(chat: Chat) -> bool:
    return chat.status == "working" or any(
        i.action and i.action.status in UNFINISHED for i in chat.items
    )
