from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target

if TYPE_CHECKING:
    from ...chat.agent import Agent

MOST = 40


class CompareVersions(Args):
    what: Literal["commits", "repair", "layouts"] = Field(
        "commits",
        description="commits: the design now against an older commit; repair: the original against "
        "the repaired copy of the last check; layouts: two layouts of the last build",
    )
    design: str | None = Field(None, description="path or name; default is the active design")
    old: str | None = Field(
        None, max_length=200, description="git revision or layout id; default is the last commit"
    )
    new: str | None = Field(
        None, max_length=200, description="git revision or layout id; default is the file as it is"
    )
    findings: bool = Field(True, description="false to skip KiCad's ERC and DRC, which is faster")


async def compare_versions(agent: Agent, args: CompareVersions) -> Outcome:
    from .sources import Side, compare_sides, opened
    from .words import change_line, finding_line, headline

    if args.what == "layouts":
        build = agent.need_build()
        known = [c.id for c in build.candidates]
        new = args.new or build.best
        old = args.old or next((c for c in known if c != new), None)
        if not new or not old:
            raise ActionError("that build has no two layouts to compare")
        if missing := [x for x in (old, new) if x not in known]:
            raise ActionError(f"there is no layout {missing[0]!r}")
        a, b = (Side(build_id=build.id, candidate_id=x) for x in (old, new))
        target = Target(tab="x-diff", build_id=build.id, candidate_id=new)
    elif args.what == "repair":
        run = agent.need_check()
        a, b = Side(run_id=run.id), Side(run_id=run.id, version="repaired")
        target = Target(tab="x-diff", run_id=run.id)
    else:
        path = agent.find_design(args.design) if args.design else agent.active_design()
        agent.activate(path)
        a = Side(design_path=path, revision=args.old or "HEAD")
        b = Side(design_path=path, revision=args.new)
        target = Target(tab="x-diff", design_path=path)
    async with opened(agent.engine, a) as one, opened(agent.engine, b) as two:
        found, _ = await compare_sides(agent.engine, one, two, findings=args.findings)
    data: dict[str, Any] = {
        "compared": [found.a, found.b],
        "changes": [change_line(c)[:300] for c in found.changes[:MOST]],
        "not_compared": "silkscreen, texts, 3D models and the drawing of the schematic",
    }
    if len(found.changes) > MOST:
        data["more_changes"] = len(found.changes) - MOST
    if f := found.findings:
        data |= {
            "new_findings": [finding_line(x)[:300] for x in f.new[:MOST]],
            "gone_findings": [finding_line(x)[:300] for x in f.gone[:MOST]],
            "findings_that_stayed": len(f.same),
        }
        if f.not_run:
            data["not_run"] = f.not_run
    return Outcome(headline(found), data, [target])


def actions() -> dict[str, Action]:
    return {
        "compare_versions": Action(
            CompareVersions,
            "Say what changed between two versions of a design: parts, nets, copper, edge, rules "
            "and findings. Use it for 'what changed since the last commit'. Costs nothing.",
            compare_versions,
            free=True,
        )
    }
