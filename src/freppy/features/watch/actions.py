from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from ...chat.actions import Action, Args, Outcome
from ...models import Target

if TYPE_CHECKING:
    from ...chat.agent import Agent


class WatchDesign(Args):
    on: bool = Field(True, description="false to stop")
    design: str | None = Field(None, description="path or name; default is the active design")


async def watch_design(agent: Agent, args: WatchDesign) -> Outcome:
    from .watcher import watches

    path = agent.find_design(args.design) if args.design else agent.active_design()
    agent.activate(path)
    target = [Target(tab="x-watch", design_path=path)]
    if args.on:
        watches(agent.engine).start(path)
        return Outcome(f"Watching {path}", {"watching": path}, target)
    await watches(agent.engine).stop(path)
    return Outcome(f"No longer watching {path}", {"stopped": path}, target)


def actions() -> dict[str, Action]:
    return {
        "watch_design": Action(
            WatchDesign,
            "Start or stop running KiCad's ERC and DRC and the code checks each time the user "
            "saves the design in KiCad. Costs nothing. Only when the user asked for it.",
            watch_design,
            free=True,
        )
    }
