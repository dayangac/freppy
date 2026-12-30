from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target

if TYPE_CHECKING:
    from ...chat.agent import Agent
    from ..source import Source


class CheckFirmware(Args):
    path: str | None = Field(
        None, max_length=500, description="file or folder of the firmware. Leave it out to list what there is"
    )
    source: Literal["check", "build", "none"] | None = Field(
        None, description="the board to hold it against; none only reads the pins; default is what is talked about"
    )
    ref: str | None = Field(None, max_length=80, description="which controller, if the board has several")
    board: str | None = Field(
        None, max_length=80, description="the board that the code is built for, only if the person said it, such as esp32dev"
    )


def _source(agent: Agent, source: str | None) -> Source:
    from ..source import Source

    if (source or agent.focus()) != "build":
        return Source(design_path=agent.active_design())
    build = agent.need_build()
    if not build.best:
        raise ActionError("that build has no finished layout yet")
    return Source(build_id=build.id, candidate_id=build.best)


async def check_firmware(agent: Agent, args: CheckFirmware) -> Outcome:
    from .model import Ask
    from .service import Service
    from .text import counts_gpio, pin_words, said
    from .words import ANSWER

    service = Service(agent.engine)
    try:
        if not args.path:
            found = await service.found()
            return Outcome(f"{len(found)} firmware projects found.", [x.model_dump() for x in found[:40]])
        if args.source == "none":
            program, text = await service.read(args.path)
            data = {
                "say": "These pins were read from the code, nothing was run. For a board from it, use the text as the description of the build.",
                "pins": [f"{pin_words(p, counts_gpio(program))} {p.name} {p.role or p.direction}"[:120] for p in program.pins[:60]],
                "not_read": [f"{x.text}: {x.why}"[:200] for x in program.not_read[:20]],
                "programs": program.programs[:20],
                "description": text,
            }  # fmt: skip
            return Outcome(f"{len(program.pins)} pins read from {program.path}.", data)
        source = _source(agent, args.source)
        result = await service.compare(source, Ask(path=args.path, ref=args.ref, board=args.board))
    except ValueError as exc:
        raise ActionError(str(exc)) from None
    data = {
        "say": "Say 'no fault found', never that the code is right. Name pin, line and net of each fault. Never guess what was not read.",
        "answer": ANSWER[result.state],
        "reasons": [
            {"state": r.state, "text": r.text[:300], "at": f"{r.file}:{r.line}" if r.file else ""}
            for r in result.reasons if r.state != "good"
        ][:24],
        "unused_nets": result.unused[:16],
        "controllers": [x.model_dump() for x in result.chips[:10]],
        "programs": result.programs[:20],
        "not_compared": result.not_compared,
    }  # fmt: skip
    where = [Target(tab="x-firmware", **source.model_dump(include={"design_path", "build_id", "candidate_id"}))]
    left = f" {result.not_compared}" if result.state == "yes" else ""
    return Outcome(f"{said(result)}{left}", data, where)


def actions() -> dict[str, Action]:
    return {
        "check_firmware": Action(
            CheckFirmware,
            "Reads the pins out of a firmware project in the workspace (Arduino, PlatformIO, ESP-IDF, Pico SDK, MicroPython, CircuitPython, "
            "STM32CubeMX, Zephyr overlay) and holds them against the board. Use it for 'does my code match this board?' or to start a board "
            "from existing firmware. Runs nothing. Costs nothing.",
            check_firmware,
            free=True,
        )
    }
