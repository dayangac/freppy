from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, NoArgs, Outcome
from ...engine.modules import supported
from .library import BlockError, get_block, load_blocks, status_of
from .router import settled

if TYPE_CHECKING:
    from ...chat.agent import Agent


class BlockParam(Args):
    name: str = Field(max_length=40)
    value: float


class AddBlock(Args):
    block: str = Field(max_length=60, description="name from list_blocks")
    params: list[BlockParam] = Field(
        default_factory=list, max_length=8, description="only what the user gave numbers for"
    )
    joins: str = Field(
        "", max_length=500, description="how it joins the board, in the user's words, if they said"
    )
    build: str | None = Field(None, description="build id; default is the last build of this chat")


async def list_blocks(agent: Agent, args: NoArgs) -> Outcome:
    found = [
        {
            "name": b.id, "about": b.about, "status": status_of(b), "ports": list(b.ports)[:8],
            "params": {n: f"{p.low:g} to {p.high:g} {p.unit}" for n, p in b.params.items()},
        }
        for b in load_blocks().values()
    ]  # fmt: skip
    return Outcome(f"{len(found)} ready blocks", found)


async def add_block(agent: Agent, args: AddBlock) -> Outcome:
    try:
        block = get_block(args.block)
    except BlockError as e:
        raise ActionError(str(e)) from None
    if status_of(block) == "draft":
        raise ActionError(f"{block.id} is a draft that did not pass its checks, so it is not used")
    params = {p.name: p.value for p in args.params}
    if problem := settled(block, params).problem:
        raise ActionError(problem)
    offered = supported(agent.build, blocks=[block.id])
    if not offered:
        raise ActionError("builds cannot take a block yet, so nothing was started")
    description, changes = agent.plan(args.build)
    change = wish(block.id, params, args.joins)
    return await agent.build(description, [*changes, change], 1, args.build, **offered)


def wish(name: str, params: dict[str, float], joins: str) -> str:
    numbers = ", ".join(f"{n} = {v:g}" for n, v in params.items())
    text = f"Use the ready block {name}{f' with {numbers}' if numbers else ''}"
    text += " in place of the parts that did its job so far."
    return f"{text} {joins.strip()}".strip()


def actions() -> dict[str, Action]:
    return {
        "list_blocks": Action(
            NoArgs, "List the ready circuit blocks, such as supplies and controllers.", list_blocks,
            free=True,
        ),
        "add_block": Action(
            AddBlock,
            "Build the last board again with a ready block in it. Takes minutes and money. Only "
            "when the user asked for it.",
            add_block, job=True,
        ),
    }  # fmt: skip
