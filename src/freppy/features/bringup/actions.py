from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target

if TYPE_CHECKING:
    from ...chat.agent import Agent

MOST_TEXT = 12_000


class FirstTest(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="default is what is talked about"
    )
    group: (
        Literal["look", "resistance", "power", "supplies", "control", "program", "signals"] | None
    ) = Field(None, description="only this part of the sheet; default is an overview")


class PinHeader(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="default is what is talked about"
    )
    kind: Literal["table", "c", "arduino", "micropython"] = "table"
    controller: str | None = Field(
        None, max_length=40, description="reference such as U1; default is every one"
    )


async def _sheet(agent: Agent, source: str | None):
    from .sheet import make_sheet

    design, run = await agent.board(source)
    return await asyncio.to_thread(make_sheet, design, agent.facts(run))


def _target(agent: Agent, source: str | None) -> list[Target]:
    if found := agent.panel(source, "x-bringup"):
        if found[0].build_id and not found[0].candidate_id:
            found[0].candidate_id = agent.need_build().best
        return found
    return [Target(tab="x-bringup", design_path=agent.active_design())]


async def first_test(agent: Agent, args: FirstTest) -> Outcome:
    from .words import basis, expected, spot

    sheet = await _sheet(agent, args.source)
    data: dict[str, Any] = {"warnings": [f"{h.title}: {h.text}" for h in sheet.hazards]}
    steps = [s for s in sheet.steps if args.group in (None, s.group)]
    if args.group is None:
        data["steps"] = [
            {"group": s.group, "title": s.title[:120], "known": s.known} for s in steps[:60]
        ]
    else:
        data["steps"] = [
            {
                "title": s.title[:160], "do": s.do[:600], "known": f"{basis(s)}. {s.why}"[:300],
                "places": [spot(p)[:160] for p in s.places[:6]],
                **({"expected": expected(s.expect)} if s.expect else {}),
            }
            for s in steps[:25]
        ]  # fmt: skip
    data["not_known"] = sheet.missing
    said = f"The first-test sheet has {len(sheet.steps)} steps and {len(sheet.hazards)} warnings."
    return Outcome(said, data, _target(agent, args.source))


async def pin_header(agent: Agent, args: PinHeader) -> Outcome:
    from .headers import NoHeader, make

    sheet = await _sheet(agent, args.source)
    chips = [c for c in sheet.controllers if args.controller in (None, c.ref)]
    if not chips:
        known = ", ".join(c.ref for c in sheet.controllers) or "none"
        raise ActionError(f"there is no such controller on this board; known: {known}")
    try:
        text = make("csv" if args.kind == "table" else args.kind, chips, sheet.name)
    except NoHeader as exc:
        raise ActionError(str(exc)) from None
    data = {"text": text[:MOST_TEXT], "about_marked_pins": [c.marks for c in chips]}
    if len(text) > MOST_TEXT:
        data["cut"] = "the text is cut here; the whole file is in the Bring-up tab"
    names = ", ".join(f"{c.ref} {c.value}" for c in chips)
    return Outcome(f"Pins of {names}, made from the circuit.", data, _target(agent, args.source))


def actions() -> dict[str, Action]:
    return {
        "first_test_sheet": Action(
            FirstTest,
            "The steps for the first test of a finished board: what to look at, where to touch, which "
            "voltage to expect and how that is known. Costs nothing.",
            first_test,
            free=True,
        ),
        "pin_header": Action(
            PinHeader,
            "The pins of the controller with their nets, as a table, C header, Arduino header or "
            "MicroPython constants. Use it for 'give me the pin header'. Costs nothing.",
            pin_header,
            free=True,
        ),
    }
