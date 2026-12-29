from __future__ import annotations

from typing import TYPE_CHECKING

from .chat import PLAN_FIRST, put_aside, start

if TYPE_CHECKING:
    from ...chat.chats import Chats
    from ...models import ChatItem

NONE = "No plan was shown in this chat yet."


class Shown:
    """The plan that the terminal showed last; its commands mean this one."""

    def __init__(self, chats: Chats) -> None:
        self.chats = chats
        self.plan_id, self.text = "", ""

    @staticmethod
    def words(item: ChatItem) -> ChatItem:
        """The page has a button where the terminal has a command."""
        if item.text != PLAN_FIRST:
            return item
        text = "Making a plan first. Nothing is built until you type /build."
        return item.model_copy(update={"text": text})

    def new(self, item: ChatItem) -> str:
        """The text of the open plan that an item brings, once."""
        plan_id = item.action.args.get("plan") if item.action else None
        if not plan_id or item.action.name == "build_plan" or plan_id == self.plan_id:
            return ""
        text = self._read(plan_id)
        if text:
            self.plan_id, self.text = plan_id, text
        return text

    def _read(self, plan_id: str) -> str:
        from ...engine import NotFound
        from .command import short_text
        from .store import Plans

        try:
            plan = Plans(self.chats.engine.root).get(plan_id)
        except (NotFound, ValueError):
            return ""
        return short_text(plan) if plan.status == "open" else ""

    def build(self) -> str:
        """Start the plan as it was shown; what to print instead if it does not start."""
        if not self.plan_id:
            return NONE
        now = self._read(self.plan_id)
        if now and now != self.text:
            self.text = now
            return f"The plan was changed since it was shown. It is now:\n\n{now}"
        start(self.chats, self.plan_id)
        return ""

    async def decline(self) -> str:
        if not self.plan_id:
            return NONE
        plan = put_aside(self.chats.engine, self.plan_id)
        if self.chats.get(plan.chat_id).status == "waiting":
            await self.chats.stop(plan.chat_id)
        return "Put aside. Nothing is built."
