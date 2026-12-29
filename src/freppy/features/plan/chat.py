from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING

from ...chat.actions import ActionError, Outcome
from ...engine.errors import Conflict
from ...models import BuildConfig, RunStatus, Usage

if TYPE_CHECKING:
    from ...chat.agent import Agent
    from ...chat.chats import Chats
    from ...engine import Engine
    from .model import BoardPlan

# The author's modules are slow to load, so each function here brings its own imports.


PLAN_FIRST = "Making a plan first. Nothing is built until you press Build this."
WITH_BLOCKS = "Building now, without a plan first, because this board uses ready blocks."


def asks_first() -> bool:
    from .store import load_settings

    return load_settings().ask


def announce(text: str, actions: list[str], blocks: bool = False) -> str:
    """What the chat says beside its actions; the model would announce a build that only plans.

    `blocks`: the board to build again has ready blocks, which a plan cannot take.
    """
    if {"build_board", "build_again"} & set(actions) and asks_first():
        return WITH_BLOCKS if blocks and "build_board" not in actions else PLAN_FIRST
    return text


async def propose(agent: Agent, spec: str, options: BuildConfig, item_id: str) -> Outcome:
    """Make a plan and show it, instead of starting to build."""
    from .cost import own_builds
    from .planner import AuthorStop, make_plan
    from .store import Plans

    engine, spent = agent.engine, Usage()
    engine.builds.check_shape(options)
    rows = await asyncio.to_thread(own_builds, engine, options.model)
    try:
        plan = await agent.stoppable(
            make_plan(
                spec, options, engine.modules.get_machine(options.machine),
                engine.modules.make_worker(options), rows=rows, left=options.max_cost_usd,
                stop=lambda: agent.stopping, spent=spent,
            )
        )  # fmt: skip
    except AuthorStop as exc:
        raise ActionError(f"no plan could be made: {exc.title}. {exc.detail}") from None
    finally:
        agent.session.charge(spent)
    plan.chat_id = agent.chat.id
    Plans(engine.root).save(plan)
    item = next(i for i in agent.chat.items if i.id == item_id)
    summary = "This board cannot be built as described" if plan.impossible else "Plan ready"
    agent._put(
        item_id, status=RunStatus.passed, summary=summary, seconds=plan.seconds, usage=plan.usage,
        args=item.action.args | {"plan": plan.id},
    )  # fmt: skip
    return Outcome(summary, brief(plan))


def brief(plan: BoardPlan) -> dict:
    """A plan as the chat model reads it."""
    from .edits import size_text, supply_text

    e = plan.estimate
    return {
        "plan": plan.id, "status": plan.status, "purpose": plan.purpose,
        "impossible": plan.impossible or None,
        "supplies": [f"{s.name}: {supply_text(s)}" for s in plan.supplies],
        "size": size_text(plan), "layers": plan.board.layers,
        "open_questions": [f"{q.text} Proposed: {q.settled}" for q in plan.questions],
        "usual_cost_usd": e.usual_usd, "stops_at_usd": e.limit_usd,
    }  # fmt: skip


def newest(agent: Agent) -> BoardPlan | None:
    if not (agent.engine.root / ".freppy" / "plan").is_dir():
        return None
    from .store import Plans

    found = Plans(agent.engine.root).of_chat(agent.chat.id)
    return found[-1] if found else None


def start(chats: Chats, plan_id: str) -> BoardPlan:
    """Approve and start in one go; nothing is stored that a later message could release."""
    from .edits import approved
    from .store import Plans

    plan = Plans(chats.engine.root).get(plan_id)
    if plan.build_id:
        raise Conflict("this plan is already built")
    if plan.status != "open":
        raise Conflict("this plan was put aside; ask for a new one")
    if not plan.chat_id:
        raise Conflict("this plan belongs to no chat; use freppy build --plan")
    approved(plan)
    chats.send(plan.chat_id, "Build this", plan=plan_id)
    return plan


def put_aside(engine: Engine, plan_id: str) -> BoardPlan:
    from .store import Plans

    plans = Plans(engine.root)
    plan = plans.get(plan_id)
    if plan.build_id:
        raise Conflict("this plan is already built")
    return plans.save(plan.model_copy(update={"status": "declined"}))


# Words that turn a yes into something other than "this plan as it stands".
OTHERWISE = {
    "but", "except", "instead", "only", "with", "without", "not", "no", "don't", "dont", "stop",
    "also", "change", "aber", "statt", "nur", "mit", "ohne", "nicht", "nein", "kein", "auch",
    "ama", "fakat", "yerine", "sadece", "ile", "hayır", "değil", "degil", "ayrıca",
}
MAX_YES = 8


def plain_yes(text: str) -> bool:
    """Whether a message can only mean the plan as it stands; the consent check comes on top."""
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.replace("\u2019", "'").lower())
    return 0 < len(words) <= MAX_YES and not OTHERWISE & set(words) and not re.search(r"\d", text)


async def build(agent: Agent, plan_id: str | None) -> Outcome:
    """Build from a plan as it stands, without asking the model for its first step again."""
    said = next((i.text for i in reversed(agent.chat.items) if i.kind == "user"), "")
    if not agent.pressed and not plain_yes(said):
        raise ActionError(
            "not built: this message may ask for more than the plan as it stands. If it names a "
            "change, make a new plan with build_board and the whole description with that change; "
            "otherwise ask the user to press Build this, or to type /build in a terminal"
        )
    from .edits import approved, build_config, build_text
    from .store import Plans

    plans = Plans(agent.engine.root)
    plan = plans.get(plan_id) if plan_id else newest(agent)
    if plan is None or plan.chat_id != agent.chat.id:
        raise ActionError("this chat has no plan yet; use build_board to make one")
    if plan.build_id:
        raise ActionError("this plan is already built; use build_board for another board")
    if plan.status == "declined":
        raise ActionError("the user put this plan aside; use build_board to make a new one")

    def started(build_id: str) -> None:
        plans.save(plan.model_copy(update={"status": "approved", "build_id": build_id}))

    return await agent.build(
        build_text(plan), [], plan.layouts,
        settle=lambda base: build_config(plan, base), approved=approved(plan), started=started,
    )  # fmt: skip
