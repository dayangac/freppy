from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...export import ExportError
from ...machine import list_machines
from ...models import Target
from ..source import Source
from .board import find
from .makers import get_maker
from .ready import compare_machines
from .service import desk_for

if TYPE_CHECKING:
    from ...chat.agent import Agent


class PrepareOrder(Args):
    maker: Literal["jlcpcb", "pcbway", "plain"] = Field(
        "jlcpcb", description="whose file formats; plain for any other maker"
    )
    source: Literal["check", "build"] | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )
    compare: bool = Field(False, description="true to list which makers can make the board")


async def prepare_order(agent: Agent, args: PrepareOrder) -> Outcome:
    if (args.source or agent.focus()) == "build":
        build = agent.need_build()
        if not build.best:
            raise ActionError("that build has no legal board to order")
        source = Source(build_id=build.id, candidate_id=build.best)
    else:
        source = Source(design_path=agent.active_design())
    named: dict[str, Any] = source.model_dump(include={"design_path", "build_id", "candidate_id"})
    try:
        origin = await find(agent.engine, source)
        order = await asyncio.to_thread(
            desk_for(agent.engine.root).order, origin, get_maker(args.maker)
        )
    except ExportError as exc:
        raise ActionError(str(exc)) from exc
    data = {
        "maker": order.title,
        "ready": not order.stops,
        "list": [f"{e.state}: {e.title}. {e.detail}"[:400] for e in order.entries],
        "download": "button in the Order tab; freppy never orders or uploads anything",
    }
    if args.compare:
        found = await asyncio.to_thread(compare_machines, origin.design, list_machines())
        data["makers"] = [
            f"{r.name}: " + ("can make it" if r.ok else "; ".join(x.detail for x in r.limits)[:300])
            for r in found
        ]
    count = len(order.stops)
    state = f"not ready, {count} to fix" if count else "files are made"
    return Outcome(
        f"Order files for {order.title}: {state}", data, [Target(tab="x-order", **named)]
    )


def actions() -> dict[str, Action]:
    return {
        "prepare_order": Action(
            PrepareOrder,
            "Make the files to order the board that is open (Gerbers, drill, parts list, "
            "placement), say what is not ready, and show the Order tab with the 3D view. Costs "
            "nothing and never orders anything.",
            prepare_order,
            free=True,
        )
    }
