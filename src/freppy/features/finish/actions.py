from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from ..source import Source
from . import words
from .desk import desk_for
from .model import Options


class FinishBoard(Args):
    routes: bool = Field(True, description="route the connections that are open")
    vias: bool = Field(False, description="add ground vias; only if the user wants them")
    texts: bool = Field(False, description="move faulty reference texts; only if the user wants it")
    nets: list[str] | None = Field(None, description="route only these nets; all if left out")
    spacing: float = Field(5, ge=1, le=50, description="mm between ground vias")
    both_sides: bool = Field(
        False, description="also use a side without copper; only if the user agrees"
    )
    source: Literal["check", "build"] | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )


def _source(agent, wanted: str | None) -> Source:
    if (wanted or agent.focus()) == "build":
        build = agent.need_build()
        if not build.best:
            raise ActionError("that build has no legal board")
        return Source(build_id=build.id, candidate_id=build.best)
    return Source(design_path=agent.active_design())


async def finish_board(agent, args: FinishBoard) -> Outcome:
    source, desk = _source(agent, args.source), desk_for(agent.engine)
    options = Options(routes=args.routes, vias=args.vias, texts=args.texts, nets=args.nets,
                      spacing=args.spacing, both_sides=args.both_sides)  # fmt: skip
    job = await desk.start(source, options)
    try:
        job = await desk.wait(job.id)
    except BaseException:
        await desk.stop(job.id)
        raise
    if job.report is None:
        raise ActionError(job.error or "the work was stopped")
    r = job.report
    data = {
        "result": words.summary(r)[:60],
        "next": "This is a preview; the user's board is as it was. In the tab Finish the user looks "
        "at it, writes it as a copy into the workspace, or downloads it.",
    }
    if r.side and r.left and not args.both_sides:
        data["one_side"] = f"All copper is on {r.side}; both_sides=true would use the other side too."
    done = []
    if args.routes:
        done.append(f"{r.closed} of {len(r.open)} open connections routed")
    if args.vias:
        done.append(f"{len(r.ground_vias)} ground vias")
    if args.texts:
        done.append(f"{sum(t.after is not None for t in r.texts)} texts moved")
    return Outcome(", ".join(done), data, [_target(source)])


def _target(source: Source) -> Target:
    return Target(tab="x-finish", **source.model_dump(include={"design_path", "build_id", "candidate_id"},
                                                      exclude_none=True))  # fmt: skip


def make_actions() -> dict[str, Action]:
    return {
        "finish_board": Action(
            FinishBoard,
            "Finish a half-done KiCad board on a copy: route what is open and say why the rest "
            "cannot be routed, add ground vias, move faulty reference texts. Nothing that is there "
            "changes. Takes seconds to a few minutes, costs nothing.",
            finish_board,
            free=True,
        )
    }
