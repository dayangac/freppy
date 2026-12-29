from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from ..source import Source

if TYPE_CHECKING:
    from ...chat.agent import Agent
    from .session import Session

Ref = Annotated[str, Field(min_length=1, max_length=80)]
# Free room between a part and the edge it is sent to, on top of what the maker needs.
EDGE_MM = 0.5


class EditLayout(Args):
    do: Literal["move", "turn", "flip", "lock", "unlock", "route", "delete_tracks", "undo", "redo"]
    parts: list[Ref] = Field([], max_length=50, description="references, such as J1")
    to_edge: Literal["left", "right", "top", "bottom"] | None = Field(
        None, description="for move: put the parts at this board edge"
    )
    right: float = Field(0, ge=-500, le=500, description="for move: mm to the right")
    down: float = Field(0, ge=-500, le=500, description="for move: mm down")
    angle: float = Field(90, ge=-360, le=360, description="for turn: degrees counter-clockwise")
    net: str | None = Field(None, max_length=300, description="for route and delete_tracks")
    lock: bool = Field(False, description="also lock the parts afterwards")


class SaveEdit(Args):
    pass


def _source(agent: Agent) -> tuple[Source, dict]:
    if agent.focus() == "build":
        build = agent.need_build()
        if not build.best:
            raise ActionError("this build has no board to edit")
        return (Source(build_id=build.id, candidate_id=build.best),
                {"build_id": build.id, "candidate_id": build.best})  # fmt: skip
    path = agent.active_design()
    return Source(design_path=path), {"design_path": path}


def _target(where: dict, refs: list[str] = ()) -> list[Target]:
    return [Target(tab="x-edit", refs=list(refs), **where)]


def _ops(session: Session, args: EditLayout) -> list:
    from .ops import Flip, Lock, Move, Rip, Route, Turn, Unlock
    from .rules import _from_side

    if args.do in ("move", "turn", "flip", "lock", "unlock") and not args.parts:
        raise ActionError("name the parts")
    state = session.state()
    if missing := [r for r in args.parts if r not in state.frames]:
        raise ActionError(f"there is no part {missing[0]!r}; parts: {', '.join(sorted(state.frames)[:60])}")
    ops: list = []
    if args.do == "move" and args.to_edge:
        if not state.board.outline:
            raise ActionError("this board has no edge")
        side, sign = args.to_edge, -1 if args.to_edge in ("left", "top") else 1
        for ref in args.parts:
            by = round(sign * (_from_side(state, ref, side) - session.ctx.edge - EDGE_MM), 3)
            flat = side in ("left", "right")
            ops.append(Move(refs=[ref], dx=by if flat else args.right, dy=args.down if flat else by))
    elif args.do == "move":
        if not args.right and not args.down:
            raise ActionError("say how far, or name an edge")
        ops.append(Move(refs=args.parts, dx=args.right, dy=args.down))
    elif args.do == "turn":
        ops.append(Turn(refs=args.parts, angle=args.angle))
    elif args.do == "flip":
        ops.append(Flip(refs=args.parts))
    elif args.do == "route":
        ops.append(Route(net=args.net))
    elif args.do == "delete_tracks":
        if args.net is None:
            raise ActionError("name the net")
        ops.append(Rip(net=args.net))
    if args.do == "lock" or args.lock and args.parts:
        ops.append(Lock(refs=args.parts))
    if args.do == "unlock":
        ops.append(Unlock(refs=args.parts))
    return ops


def _same_file(session: Session) -> None:
    from .origin import CHANGED, has_changed
    from .perform import Refused

    if has_changed(session):
        raise Refused(f"{CHANGED}. In the tab Edit the user can start again from the file, or keep "
                      "the edits as a copy")  # fmt: skip


async def edit_layout(agent: Agent, args: EditLayout) -> Outcome:
    from .perform import Refused
    from .router import desk_of

    source, where = _source(agent)

    def run(session: Session) -> list[str]:
        with session.lock:
            start = session.at
            if args.do in ("undo", "redo"):
                getattr(session, args.do)()
                return [f"{args.do} done"]
            said = []
            try:
                for op in _ops(session, args):
                    said.append(session.do(op)["says"])
            except Refused:
                # All of a request or nothing of it.
                session.go(start)
                raise
            return said

    try:
        _, session = await desk_of(agent.engine).open(source)
        await asyncio.to_thread(_same_file, session)
        said = await asyncio.to_thread(run, session)
        verdict = await asyncio.to_thread(lambda: session.verdict)
    except Refused as exc:
        raise ActionError(str(exc)) from None
    data = {
        "done": said,
        "finished": verdict.finished,
        "wrong": [f.title for f in verdict.errors[:12]],
        "warnings": [f.title for f in verdict.findings if f.severity == "warning"][:6],
        "saved": False,
    }
    state = "the board is finished" if verdict.finished else f"{len(verdict.errors)} things are wrong"
    return Outcome(f"{'. '.join(said)}; {state}; not saved yet", data, _target(where, args.parts))


async def save_edit(agent: Agent, args: SaveEdit) -> Outcome:
    from .perform import Refused
    from .router import desk_of
    from .save import kicad_fill, save_build, save_copy

    source, where = _source(agent)
    engine = agent.engine
    try:
        _, session = await desk_of(engine).open(source)
        await asyncio.to_thread(_same_file, session)
        if session.at == 0:
            raise Refused("Nothing was changed yet")
        if source.build_id:
            made = save_build(engine, session, source.build_id, source.candidate_id)
            build = await engine.builds.wait(made)
            data = {"build": made, "kicad": build.kicad, "status": build.status.value,
                    "reasons": build.reasons}  # fmt: skip
            return Outcome(f"saved as version {made}, KiCad: {build.kicad}", data,
                           [Target(tab="board", build_id=made, candidate_id=build.best)])  # fmt: skip
        await asyncio.to_thread(session.refill, kicad_fill(engine, session))
        done = await asyncio.to_thread(save_copy, engine, session)
    except Refused as exc:
        raise ActionError(str(exc)) from None
    return Outcome(f"saved a copy as {done['path']}", done, _target(where))


ACTIONS = {
    "edit_layout": Action(
        EditLayout,
        "change the board by hand: move, turn, flip or lock parts, delete or route tracks of a net, "
        "undo or redo; only the affected tracks are routed again; costs nothing and changes no file",
        edit_layout,
        free=True,
    ),
    "save_edited_layout": Action(
        SaveEdit,
        "save the board edited by hand: a new version of the build, or a copy beside the user's "
        "design; the original stays; only when the user asks to save",
        save_edit,
    ),
}
