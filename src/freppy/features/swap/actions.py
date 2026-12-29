from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from .model import MOST_TEXT

if TYPE_CHECKING:
    from ...chat.agent import Agent
    from ..source import Source
    from .model import Ask


class SwapPart(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="default is what is talked about"
    )
    ref: str = Field(max_length=80, description="the part on the board, such as C3")
    part: str | None = Field(
        None, max_length=250,
        description="what the person has: Library:Name of a KiCad symbol or footprint, or project:Name. Use `find` first if unsure",
    )  # fmt: skip
    value: str | None = Field(
        None, max_length=200, description="its value as the person said it, such as '100n 25V X7R'"
    )
    footprint: str | None = Field(
        None, max_length=250, description="only if a symbol comes in several packages"
    )
    pins: str | None = Field(
        None,
        max_length=MOST_TEXT,
        description="only a pin order that the person stated, never one from memory",
    )
    facts: str | None = Field(
        None, max_length=MOST_TEXT,
        description="only ratings that the person stated, never from memory, such as '25V, 1A, dropout 1.1V, input to 15V'",
    )  # fmt: skip
    old_facts: str | None = Field(
        None,
        max_length=MOST_TEXT,
        description="the same about the part on the board; only what the person stated",
    )
    find: str | None = Field(
        None, max_length=100, description="search the libraries for a part instead of comparing"
    )
    make: bool = Field(False, description="save a new version; only if the person asked for it")
    anyway: bool = Field(
        False,
        description="only if the person knows that the answer is 'Cannot be known' and wants it anyway",
    )


def _ask(args: SwapPart) -> Ask:
    from .model import Ask

    return Ask(**args.model_dump(include=set(Ask.model_fields)))


def _source(agent: Agent, source: str | None) -> Source:
    from ..source import Source

    if (source or agent.focus()) != "build":
        return Source(design_path=agent.active_design())
    build = agent.need_build()
    if not build.best:
        raise ActionError("that build has no finished layout yet")
    return Source(build_id=build.id, candidate_id=build.best)


async def swap_part(agent: Agent, args: SwapPart) -> Outcome:
    from .parts import search
    from .service import Service
    from .words import ANSWER, made_text, said

    if args.find:
        hits = await asyncio.to_thread(search, args.find, 8)
        data = [{"part": h.source, "about": h.about[:120], "footprint": h.footprint} for h in hits]
        return Outcome(f"{len(hits)} library parts found.", data)
    source, service = _source(agent, args.source), Service(agent.engine)
    where = [
        Target(
            tab="x-swap", **source.model_dump(include={"design_path", "build_id", "candidate_id"})
        )
    ]
    try:
        made = await service.make(source, _ask(args), args.anyway) if args.make else None
        found = made.result if made else await service.compare(source, _ask(args))
    except ValueError as exc:
        raise ActionError(str(exc)) from None
    data = {
        "say": "Never promise that it fits. Say 'no fault found', and what was not compared. Never state a price or stock.",
        "answer": ANSWER[found.state],
        "reasons": [
            {"state": r.state, "text": r.text[:300], **({"ask_the_person_for": r.ask} if r.ask else {})}
            for r in found.reasons[:16]
        ],
        "pins": [f"{p.number} {p.name} on {p.net or 'no net'}: {p.why or p.state}"[:140] for p in found.pairs[:24]],
        "tracks": None if found.same_pads is None else "stay" if found.same_pads else "are laid again",
        "not_compared": found.not_compared,
    }  # fmt: skip
    if made:
        kicad = ""
        if made.build_id:
            agent.session.touch(build_ids=[*agent.chat.build_ids, made.build_id])
            build = await agent.engine.builds.wait(made.build_id)
            data |= {"kicad": build.kicad, "status": build.status.value, "faults": build.reasons}
            kicad = f" KiCad: {build.kicad}."
            where = [Target(tab="board", build_id=made.build_id, candidate_id=build.best)]
        return Outcome(
            f"{said(found)} {made_text(made)}{kicad}",
            data | {"made": made.model_dump(exclude={"result"})},
            where,
        )
    left = f" {found.not_compared}" if found.state == "yes" else ""
    return Outcome(f"{said(found)}{left}", data, where)


def actions() -> dict[str, Action]:
    return {
        "swap_part": Action(
            SwapPart,
            "Compares a part of the board with another one that the person has, pin by pin and by its ratings, and on request saves "
            "a new version with it. Use it for 'I have no 10uF 0805, only 0603' or 'can I use an LD1117 for U2?'. Knows no prices or stock. Costs nothing.",
            swap_part,
            free=True,
        )
    }
