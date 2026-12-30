from __future__ import annotations

import difflib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..engine import Conflict, NotFound
from ..features import feature_actions
from ..models import Layers, Target
from . import describe

if TYPE_CHECKING:
    from .agent import Agent

MAX_CHANGE = 2000


class ActionError(ValueError):
    """Why an action was not done, in words for the model."""


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(Args):
    pass


class OpenDesign(Args):
    design: str = Field(description="path or name from the state")


class CheckDesign(Args):
    design: str | None = Field(None, description="path or name; default is the active design")
    deep: bool = Field(False, description="read the datasheet of every chip; costs more")
    repair: bool = Field(
        True,
        description="false if the user wants no repairs: the check then only reports, and never "
        "stops to ask for an approval",
    )


class BuildBoard(Args):
    description: str = Field(
        min_length=3,
        max_length=8000,
        description="what the board must do, in the user's words with all their numbers; add no "
        "demands of your own",
    )
    layouts: int = Field(1, ge=1, le=200, description="more than 1 tries that many, keeps the best")


class BuildAgain(Args):
    change: str = Field(
        min_length=3,
        max_length=MAX_CHANGE,
        description="only what must change in the circuit, with numbers; code adds the old "
        "description and keeps edge and layers",
    )
    build: str | None = Field(None, description="build id; default is the last build of this chat")
    layouts: int = Field(1, ge=1, le=200, description="more than 1 tries that many, keeps the best")


class Relayout(Args):
    smaller: bool = Field(
        False, description="true for 'smaller' without a size: code picks the size, so give none"
    )
    shape: Literal["fit", "rect", "circle", "polygon"] | None = Field(
        None, description="fit hugs the parts; leave out what the user did not ask to change"
    )
    width: float | None = Field(
        None, gt=0, le=1000,
        description="mm; the diameter of a circle. Only if the user gave a size, code picks one "
        "otherwise",
    )  # fmt: skip
    height: float | None = Field(None, gt=0, le=1000, description="mm")
    corner: float | None = Field(
        None, ge=0, le=100, description="corner radius in mm; 3 for 'round corners' without a size"
    )
    margin: float | None = Field(None, ge=0, le=100, description="mm between parts and edge")
    points: list[tuple[float, float]] | None = Field(
        None, min_length=3, max_length=500, description="corners of a polygon in mm, as [x, y]"
    )
    layers: Layers | None = Field(None, description="copper layers; 1 for 'single layer'")
    machine: str | None = Field(None, description="another machine, if the user named one")
    build: str | None = Field(None, description="build id; default is the last build of this chat")
    layouts: int | None = Field(None, ge=1, le=200, description="how many to try")


Source = Literal["check", "build"]


class Find(Args):
    kind: Literal["finding", "part", "net", "layout"]
    query: str = Field(
        max_length=200,
        description="exact id, reference or net name, or words to search for; for layouts also "
        "'best' or 'all'",
    )
    source: Source | None = Field(
        None, description="'check' for the active design, 'build' for the last built board"
    )


class Show(Args):
    tab: Literal["board", "frep", "circuit", "findings", "layouts", "report", "steps"] = Field(
        description="frep shows the board as distance fields, with places narrower than a chosen "
        "gap, and a part as a formula; use it for questions about the FRep, the field, spacing or "
        "clearances"
    )
    source: Source | None = Field(None, description="as in find")
    finding: str | None = Field(None, description="finding id")
    layout: str | None = Field(None, description="layout id")
    refs: list[str] = Field([], max_length=50, description="parts to highlight")
    nets: list[str] = Field([], max_length=50, description="nets to highlight")


@dataclass
class Outcome:
    """`seen` is false when the model learns nothing it needs from the data."""

    summary: str
    data: Any = None
    targets: list[Target] | None = None
    seen: bool = True


@dataclass(frozen=True)
class Action:
    args: type[Args]
    about: str
    run: Callable[[Agent, Any], Awaitable[Outcome]]
    job: bool = False
    free: bool = False


def problems(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in error.errors()[:5]
    )


async def list_designs(agent: Agent, args: NoArgs) -> Outcome:
    found = agent.designs()
    return Outcome(describe.number(len(found), "design") + " in the workspace", found)


async def open_design(agent: Agent, args: OpenDesign) -> Outcome:
    path = agent.find_design(args.design)
    design = await agent.load(path)
    aside = agent.locked(path)
    if not aside:
        agent.activate(path)
    run = agent.last_check(path)
    brief = describe.design_brief(design)
    tab = "board" if design.board else "circuit"
    return Outcome(
        f"{design.name}: {describe.number(len(design.parts), 'part')}, "
        f"{describe.number(len(design.nets), 'net')}",
        {
            "path": path,
            **brief,
            "parts_list": describe.parts_list(design),
            "last_check": describe.check_brief(run) if run else "never checked",
        }
        | (
            {"note": f"Only looked at. {agent.running()}, so the active board stays."}
            if aside
            else {}
        ),
        [Target(tab=tab, design_path=path)] if aside else agent.panel("check", tab),
    )


async def check_design(agent: Agent, args: CheckDesign) -> Outcome:
    path = agent.find_design(args.design) if args.design else agent.active_design()
    agent.activate(path)
    return await agent.check(path, deep=args.deep, repair=args.repair)


async def build_board(agent: Agent, args: BuildBoard) -> Outcome:
    return await agent.build(args.description, [], args.layouts)


async def build_again(agent: Agent, args: BuildAgain) -> Outcome:
    description, changes = agent.plan(args.build)
    return await agent.build(description, [*changes, args.change], args.layouts, args.build)


async def relayout(agent: Agent, args: Relayout) -> Outcome:
    return await agent.relayout(args)


def _match(query: str, names: list[str], what: str) -> str:
    """The one name that is meant: exact first, then whatever the case."""
    if query in names:
        return query
    same = [n for n in names if n.lower() == query.lower()]
    if len(same) == 1:
        return same[0]
    near = same or [n for n in names if query.lower() in n.lower()]
    hint = f"; similar: {', '.join(near[:12])}" if near else ""
    raise ActionError(f"there is no {what} {query!r}{hint}")


async def find(agent: Agent, args: Find) -> Outcome:
    if args.kind == "layout":
        return _find_layout(agent, args.query)
    if args.kind == "finding":
        return await _find_finding(agent, args)
    design, run = await agent.board(args.source)
    if args.kind == "net":
        name = _match(args.query, [n.name for n in design.nets], "net")
        targets = agent.panel(args.source, "circuit", nets=[name])
        return Outcome(f"Net {name}", describe.net_data(design, name, run), targets)
    refs = [p.ref for p in design.parts]
    try:
        ref = _match(args.query, refs, "part")
    except ActionError:
        words = args.query.lower()
        same = [
            p.ref
            for p in design.parts
            if words and any(words in (v or "").lower() for v in (p.value, p.mpn, p.footprint))
        ]
        if not same:
            raise
        if len(same) > 1:
            brief = [p for p in describe.parts_list(design) if p["ref"] in same]
            return Outcome(f"{len(same)} parts match", brief[:40])
        ref = same[0]
    facts = agent.facts(run)
    targets = agent.panel(args.source, "circuit", refs=[ref])
    return Outcome(f"Part {ref}", describe.part_data(design, ref, run, facts), targets)


async def _find_finding(agent: Agent, args: Find) -> Outcome:
    if args.source == "build" or (args.source is None and agent.focus() == "build"):
        raise ActionError("findings belong to checks; for a built board look at its layouts")
    run = agent.need_check()
    words = args.query.lower().split()

    def fits(f: Any) -> bool:
        places = " ".join(f"{loc.ref or ''} {loc.net or ''}" for loc in f.locations)
        text = f"{f.id} {f.rule} {f.title} {f.detail} {places}".lower()
        return all(w in text for w in words)

    found = [f for f in run.findings if f.id == args.query]
    if not found:
        groups = describe.faults(run.findings)
        groups += [[f] for f in run.findings if f.is_gap]
        found = [next(f for f in g if fits(f)) for g in groups if any(fits(f) for f in g)]
    if not found:
        raise ActionError(f"the last check has no finding that matches {args.query!r}")
    targets = agent.panel("check", "findings", finding=found[0].id)
    design = await agent.load(run.design_path)
    details = [describe.finding_data(f, run, design) for f in found[:4]]
    data = {"matches": len(found), "findings": details}
    if found[4:]:
        data["more"] = [describe.finding_line([f]) for f in found[4:30]]
    return Outcome(describe.number(len(found), "finding"), data, targets)


def _find_layout(agent: Agent, query: str) -> Outcome:
    build = agent.need_build()
    if not build.candidates:
        raise ActionError("that build has no layouts")
    if query.lower() in ("all", ""):
        lines = [describe.layout_line(c, build) for c in build.candidates[:25]]
        data = {"tried": len(build.candidates), "layouts": lines}
        return Outcome(describe.number(len(build.candidates), "layout"), data,
                       agent.panel("build", "layouts"))  # fmt: skip
    if query.lower() == "best":
        if not build.best:
            raise ActionError("that build has no legal layout; ask for 'all' to see why")
        query = build.best
    name = _match(query, [c.id for c in build.candidates], "layout")
    candidate = next(c for c in build.candidates if c.id == name)
    return Outcome(f"Layout {name}", describe.layout_data(candidate, build),
                   agent.panel("build", "board", layout=name))  # fmt: skip


async def show(agent: Agent, args: Show) -> Outcome:
    return Outcome(f"Showing {args.tab}", None, await agent.target(args), seen=False)


async def stop_job(agent: Agent, args: NoArgs) -> Outcome:
    return await agent.stop_job()


ACTIONS: dict[str, Action] = {
    "list_designs": Action(NoArgs, "List the designs in the workspace.", list_designs),
    "open_design": Action(
        OpenDesign, "Make a design the active one and get its parts and last check.", open_design
    ),
    "check_design": Action(
        CheckDesign,
        "Check a design for mistakes. Takes minutes and money. Only when the user asked for it.",
        check_design,
        job=True,
    ),
    "build_board": Action(
        BuildBoard,
        "Make a new board from a description. Takes minutes and money. Only when the user asked "
        "for it.",
        build_board,
        job=True,
    ),
    "build_again": Action(
        BuildAgain,
        "Build a board again with a change to its circuit. Takes minutes and money. Only when the "
        "user asked for the change. For size, edge, corners and layers use relayout.",
        build_again,
        job=True,
    ),
    "relayout": Action(
        Relayout,
        "Lay out the same circuit again with another size, edge, corners, layer count or machine. "
        "Costs nothing. Only when the user asked for the change.",
        relayout,
        job=True,
        free=True,
    ),
    "find": Action(Find, "Look up a finding, part, net or layout and get its data.", find),
    "show": Action(Show, "Show something in the side panel.", show),
    "stop_job": Action(NoArgs, "Stop the check or build that is running.", stop_job),
}

ACTIONS |= feature_actions(ACTIONS)

# These read, or write only files of their own. Any other action waits for the running job.
READERS = {
    "list_designs", "open_design", "find", "show", "stop_job", "list_blocks", "show_models",
    "show_schematic", "first_test_sheet", "pin_header", "does_it_fit", "compare_versions",
    "swap_part", "convert_part", "prepare_order",
}  # fmt: skip


def beside_a_job(name: str, action: Action, args: Args) -> bool:
    """Whether an action can be done while a check or a build runs."""
    return name in READERS and not action.job and not getattr(args, "make", False)


EXPECTED = (ActionError, NotFound, Conflict, ValueError, OSError)


def guide() -> str:
    """The actions as the model reads them, made from the argument types."""
    return "\n".join(form(name) for name in ACTIONS)


def form(name: str) -> str:
    """One action with its fields and their allowed values."""
    action = ACTIONS[name]
    out = [f"- {name}: {action.about}"]
    schema = action.args.model_json_schema()
    for arg, info in schema.get("properties", {}).items():
        kinds = [k for k in info.get("anyOf", [info]) if k.get("type") != "null"]
        kind = "/".join(
            "|".join(map(repr, k["enum"])) if "enum" in k else k.get("type", "") for k in kinds
        )
        need = "required" if arg in schema.get("required", []) else "optional"
        about = f": {info['description']}" if "description" in info else ""
        out.append(f"    {arg} ({kind}, {need}){about}")
    return "\n".join(out)


def right_form(name: str) -> str:
    """The form of an action, or for an unknown name that of the nearest one."""
    near = [name] if name in ACTIONS else difflib.get_close_matches(name, ACTIONS, 1)
    return form(near[0]) if near else f"one of: {', '.join(ACTIONS)}"
