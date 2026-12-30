from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from ..source import Source
from .desk import desk_for
from .words import cause_lines, offer_line


class WhyFailed(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )
    seconds: float = Field(60, ge=5, le=300, description="most time for trying ways out")
    take: int | None = Field(
        None, ge=1, le=9,
        description="make a new version of this offer, 1 is the first; only if the person chose it",
    )  # fmt: skip


async def why_failed(agent, args: WhyFailed) -> Outcome:
    desk = desk_for(agent.engine)
    if (args.source or agent.focus()) == "build":
        build = agent.need_build()
        layout = desk.layout_of(build.id)
        source = Source(build_id=build.id, candidate_id=layout or "none")
        where = Target(tab="x-why", build_id=build.id, candidate_id=layout)
    else:
        path = agent.active_design()
        source, where = Source(design_path=path), Target(tab="x-why", design_path=path)
    job = await desk.latest(source) if args.take else None
    if job is None or job.state != "done":
        job = await desk.start(source, seconds=args.seconds)
        try:
            job = await desk.wait(job.id)
        except BaseException:
            await desk.stop(job.id)
            raise
    if job.state != "done":
        raise ActionError(job.error or "the search was stopped")
    offers = job.report.offers
    data = {
        "say": "Name the causes in plain words. Offer only what is under `works`, with its cost and what it "
        "gives up. Never offer a change of your own as working.",
        "causes": [" ".join(cause_lines(c))[:500] for c in job.report.causes[:6]],
        "works": [f"{n}. {offer_line(o)}" for n, o in enumerate(offers, 1)],
        "tried": sum(job.report.tried.values()), "notes": job.report.notes,
    }  # fmt: skip
    if args.take:
        if args.take > len(offers):
            raise ActionError(f"there are only {len(offers)} offers")
        chosen = offers[args.take - 1]
        job = await desk.take(job.id, chosen.id)
        if build_id := job.builds.get(chosen.id):
            agent.session.touch(build_ids=[*agent.chat.build_ids, build_id])
            made = await agent.engine.builds.wait(build_id)
            data |= {"kicad": made.kicad, "status": made.status.value, "faults": made.reasons}
            where = Target(tab="board", build_id=build_id, candidate_id=made.best)
            return Outcome(f"New version: {chosen.title}. KiCad: {made.kicad}.", data, [where])
        return Outcome(f"A copy with this change is at {job.copies[chosen.id]}.", data, [where])
    if not job.report.causes:
        return Outcome("No connection is open on this board.", data, [where])
    works = f"{len(offers)} ways out work" if len(offers) != 1 else "1 way out works"
    return Outcome(f"{job.report.causes[0].title}. {works}.", data, [where])


def actions() -> dict[str, Action]:
    return {
        "why_failed": Action(
            WhyFailed,
            "Says why a build failed or why connections of a board stay open, and tries ways out in code: "
            "move one part, exchange two, a larger board, another layer. Offers only what passed KiCad's "
            "check, and makes the chosen one a new version. Takes up to a minute, costs nothing.",
            why_failed,
            free=True,
        )
    }
