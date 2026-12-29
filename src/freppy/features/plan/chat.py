from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ...chat.actions import ActionError, Outcome
from ...models import BuildConfig, RunStatus, Usage

if TYPE_CHECKING:
    from ...chat.agent import Agent
    from .model import BoardPlan

# The author's modules are slow to load, so each function here brings its own imports.


def asks_first() -> bool:
    from .store import load_settings

    return load_settings().ask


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


def released(agent: Agent) -> str | None:
    """Take the plan that the user approved on the page, once per press of the button."""
    if not (agent.engine.root / ".freppy" / "plan").is_dir():
        return None
    from .store import Plans

    plans = Plans(agent.engine.root)
    ready = [p for p in plans.of_chat(agent.chat.id) if p.status == "approved" and not p.build_id]
    if not ready:
        return None
    # Open again until the build stands, so that a failed start is not repeated unasked.
    plans.save(ready[-1].model_copy(update={"status": "open"}))
    return ready[-1].id


async def build(agent: Agent, plan_id: str | None) -> Outcome:
    """Build from a plan as it stands, without asking the model for its first step again."""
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
