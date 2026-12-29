from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from ...chat.actions import Action, Args, Outcome

if TYPE_CHECKING:
    from ...chat.agent import Agent


class BuildPlan(Args):
    plan: str | None = Field(None, description="plan id; default is the newest plan of this chat")


async def build_plan(agent: Agent, args: BuildPlan) -> Outcome:
    from .chat import build

    return await build(agent, args.plan)


def actions() -> dict[str, Action]:
    return {
        "build_plan": Action(
            BuildPlan,
            "Build the board of the plan that the user sees, with their changes. Takes minutes and "
            "money. Only when the user says that this plan should be built. The user changes lines "
            "of a plan on its card; for another board use build_board, which makes a new plan.",
            build_plan,
            job=True,
        )
    }
