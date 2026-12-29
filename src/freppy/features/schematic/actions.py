from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...export import ExportError
from ...ingest import IngestError
from ...models import Target
from ..source import Source
from .service import desk_for, find

if TYPE_CHECKING:
    from ...chat.agent import Agent


class ShowSchematic(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )
    ref: str | None = Field(None, max_length=100, description="a part to mark, like U1")
    net: str | None = Field(None, max_length=300, description="a net to mark, like GND")


async def show_schematic(agent: Agent, args: ShowSchematic) -> Outcome:
    if (args.source or agent.focus()) == "build":
        build = agent.need_build()
        if not build.best:
            raise ActionError("that build has no legal board to draw")
        source = Source(build_id=build.id, candidate_id=build.best)
    else:
        source = Source(design_path=agent.active_design())
    named: dict[str, Any] = source.model_dump(include={"design_path", "build_id", "candidate_id"})
    desk = desk_for(agent.engine.root)
    try:
        origin = await find(agent.engine, source)
        if args.ref and args.ref not in {p.ref for p in origin.design.parts}:
            raise ActionError(f"there is no part {args.ref!r}")
        if args.net and args.net not in {n.name for n in origin.design.nets}:
            raise ActionError(f"there is no net {args.net!r}")
        view = await asyncio.to_thread(desk.view, origin)
        proof = None if origin.own else await asyncio.to_thread(desk.proof, origin)
    except (ExportError, IngestError) as exc:
        raise ActionError(str(exc)) from exc
    data: dict[str, Any] = {
        "sheets": [{"title": s.title[:100], "parts": s.refs[:80]} for s in view.sheets[:20]],
        "drawn_by": "the user, in KiCad" if origin.own else "freppy, from the netlist",
    }
    if proof:
        data |= {
            "kicad_says_same_netlist": proof.ok,
            "problems": [p[:300] for p in proof.problems[:10]],
            "about_the_circuit": [c[:300] for c in proof.circuit[:10]],
            "download": "button 'KiCad project' in the Schematic tab",
        }
    refs, nets = [args.ref] if args.ref else [], [args.net] if args.net and not args.ref else []
    count = len(view.sheets)
    return Outcome(
        f"Schematic, {count} {'sheet' if count == 1 else 'sheets'}",
        data, [Target(tab="x-schematic", refs=refs, nets=nets, **named)],
    )  # fmt: skip


def actions() -> dict[str, Action]:
    return {
        "show_schematic": Action(
            ShowSchematic,
            "Show the schematic of the design or board that is open, and mark a part or a net. A "
            "built board gets a drawing and a KiCad project to download. Costs nothing.",
            show_schematic,
            free=True,
        )
    }
