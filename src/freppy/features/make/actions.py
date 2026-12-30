from __future__ import annotations

import asyncio
from typing import Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from .commands import report
from .job import make
from .router import folder
from .setup import CUT_TOOLS, MACHINES, TRACE_TOOLS, make_setup, parse_tool, plain_error


class MillBoard(Args):
    machine: str = Field(
        "srm-20",
        description="one of "
        + ", ".join(f"{k} ({m.title})" for k, m in MACHINES.items())
        + "; grbl for any other small mill that runs G-code",
    )
    tool: str = Field(
        "1/64",
        description=f"for the traces: {', '.join(TRACE_TOOLS)}, a diameter in mm, or "
        "v<angle>/<tip in mm> for a V-bit",
    )
    cutter: str = Field("1/32", description=f"for holes and outline: {', '.join(CUT_TOOLS)}, or mm")
    cutter_length: float | None = Field(
        None, description="how deep the cutter can cut, in mm; only a number that the user gave"
    )
    thickness: float | None = Field(
        None, description="board thickness in mm; only a number that the user measured or gave"
    )
    bite: float = Field(
        0, ge=0, le=0.2,
        description="mm that the tool may cut into tracks to pass a narrow gap; only if the user "
        "agreed to thinner tracks",
    )  # fmt: skip
    uneven: float | None = Field(
        None, description="how many mm the copper may lie higher or lower than where Z is set to "
        "zero; only a number that the user measured or gave",
    )  # fmt: skip
    source: Literal["check", "build"] | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )


async def mill_board(agent, args: MillBoard) -> Outcome:
    design, _ = await agent.board(args.source)
    try:
        setup = make_setup(
            machine=args.machine, tool=parse_tool(args.tool, TRACE_TOOLS), bite=args.bite,
            cutter=parse_tool(args.cutter, CUT_TOOLS, args.cutter_length),
            thickness=args.thickness, uneven=args.uneven,
        )  # fmt: skip
        made = await asyncio.to_thread(make, design, setup, folder(agent.engine))
    except ValueError as error:
        raise ActionError(plain_error(error)) from error
    total = sum(r.total for r in made.reach)
    good = sum(r.ok for r in made.reach)
    data = {
        "result": report(made)[:40],
        "files": [f.name for f in made.files],
        "size_mm": made.size,
        "caution": made.caution,
        "next": "The user downloads the files, or opens them in mods, in the tab Make. freppy "
        "never starts a machine.",
    }
    word = "files are ready" if made.clean else "files made, but some nets do not come out right"
    rough = any(r.level and r.level.warning for r in made.reach)
    return Outcome(
        f"{MACHINES[args.machine].title}: {word}, {good} of {total} nets separate and whole"
        + (", but the board is less flat than the cut allows" if rough else ""),
        data,
        _target(agent, args.source),
    )


def _target(agent, source: str | None) -> list[Target]:
    if (source or agent.focus()) == "build":
        build = agent.need_build()
        return [Target(tab="x-make", build_id=build.id, candidate_id=build.best)]
    return [Target(tab="x-make", design_path=agent.chat.design_path)]


def make_actions() -> dict[str, Action]:
    return {
        "mill_board": Action(
            MillBoard,
            "Write files to mill or laser the board at home: pictures for MIT mods, G-code, or "
            "RML for a Roland SRM-20, and check which gaps the tool cannot enter. Takes seconds, "
            "costs nothing.",
            mill_board,
            free=True,
        )
    }
