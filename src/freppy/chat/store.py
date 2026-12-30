from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from ..engine import Conflict, NotFound
from ..engine.store import RUN_ID, RunStore, write_atomic
from ..models import Chat, ChatEvent, Layers, Outline, Usage


class Plan(BaseModel):
    """What a build was asked for, kept apart so that a later change can join it again."""

    description: str
    changes: list[str] = []
    notes: dict[str, Any] = {}
    # What a new layout changed; a later build of the circuit keeps it.
    outline: Outline | None = None
    layers: Layers | None = None
    machine: str | None = None
    blocks: list[str] = []


class ChatState(BaseModel):
    """Bookkeeping that has no place in the shared Chat model."""

    own: Usage = Usage()
    before: dict[str, Usage] = {}
    focus: Literal["check", "build"] | None = None
    plans: dict[str, Plan] = {}


class ChatStore(RunStore):
    """`events.jsonl` is the truth; `chat.json` is the head of it, so that lists are quick."""

    def __init__(self, folder: Path, chat_id: str) -> None:
        if not RUN_ID.fullmatch(chat_id):
            raise NotFound(f"no such chat: {chat_id[:80]}")
        super().__init__(folder, chat_id)
        self._log = self.dir / "events.jsonl"

    def exists(self) -> bool:
        return (self.dir / "chat.json").is_file()

    def lock(self) -> None:
        try:
            super().lock()
        except Conflict:
            raise Conflict("this chat is active in another process") from None
        except FileNotFoundError:
            raise NotFound(f"no such chat: {self.dir.name}") from None

    def head(self) -> Chat:
        try:
            return Chat.model_validate_json((self.dir / "chat.json").read_bytes())
        except FileNotFoundError:
            raise NotFound(f"no such chat: {self.dir.name}") from None

    def save_head(self, chat: Chat) -> None:
        write_atomic(
            self.dir / "chat.json", chat.model_copy(update={"items": []}).model_dump_json()
        )

    def load_state(self) -> ChatState:
        try:
            return ChatState.model_validate_json((self.dir / "state.json").read_bytes())
        except (FileNotFoundError, ValidationError):
            return ChatState()

    def save_state(self, state: ChatState) -> None:
        write_atomic(self.dir / "state.json", state.model_dump_json())

    def append(self, event: ChatEvent) -> None:
        with self._log.open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")

    def refuse(self, name: str, args: str, reason: str) -> None:
        """Keep a call that never ran, so that a miss can be explained later."""
        kept = {"ts": time.time(), "name": name, "args": args, "reason": reason}
        with (self.dir / "refused.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(kept, ensure_ascii=False) + "\n")

    def tail(self, offset: int = 0) -> tuple[list[ChatEvent], int]:
        """Complete events from a byte offset on, and the offset after them."""
        try:
            with self._log.open("rb") as f:
                f.seek(offset)
                raw = f.read()
        except FileNotFoundError:
            return [], offset
        events = []
        for line in raw.split(b"\n")[:-1]:
            try:
                events.append(ChatEvent.model_validate_json(line))
            except ValidationError:
                break
            offset += len(line) + 1
        return events, offset

    def load(self, *, repair: bool = False) -> tuple[Chat, int]:
        """The chat and its last seq. `repair` drops a torn final write; hold the lock for it."""
        events, end = self.tail()
        if repair and self._log.exists() and self._log.stat().st_size > end:
            os.truncate(self._log, end)
        chat, items = self.head(), {}
        for event in events:
            if event.chat:
                chat = event.chat
            if event.item:
                items[event.item.id] = event.item
        chat.items = list(items.values())
        return chat, events[-1].seq if events else 0
