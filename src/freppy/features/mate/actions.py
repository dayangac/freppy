from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from ...chat.actions import Action, ActionError, Args, Outcome
from ...models import Target
from .things import MOST_TEXT

if TYPE_CHECKING:
    from ...chat.agent import Agent

Known = Literal[
    "qwiic", "stemma4", "grove", "oled", "bme280", "dht", "hcsr04", "servo", "swd10", "tc2030", "pi", "uno",
]  # fmt: skip


class DoesItFit(Args):
    source: Literal["check", "build"] | None = Field(
        None, description="default is what is talked about"
    )
    connector: str | None = Field(
        None,
        max_length=40,
        description="reference such as J3; without it the connectors are listed",
    )
    thing: Known | None = Field(
        None,
        description="what plugs in; qwiic is also STEMMA QT. Anything else, such as an FTDI cable or a Pmod, needs `pins`",
    )
    pins: str | None = Field(
        None, max_length=MOST_TEXT,
        description="only a pin order that the person stated, never one from memory; ask for it. Such as '1 GND, 2 VCC 3.3V, 3 SCL, 4 SDA'",
    )  # fmt: skip
    gives: bool = Field(False, description="with `pins`: the thing brings the supply")
    variant: str | None = Field(None, max_length=40, description="only if the person said which")
    side: Literal["top", "bottom"] | None = None


def _target(agent: Agent, source: str | None) -> list[Target]:
    if found := agent.panel(source, "x-mate"):
        if found[0].build_id and not found[0].candidate_id:
            found[0].candidate_id = agent.need_build().best
        return found
    return [Target(tab="x-mate", design_path=agent.active_design())]


async def does_it_fit(agent: Agent, args: DoesItFit) -> Outcome:
    from .compare import Bench
    from .service import held
    from .words import ANSWER, origin, said

    design, run = await agent.board(args.source)
    bench = await asyncio.to_thread(Bench, design, agent.facts(run))
    where = _target(agent, args.source)
    if args.connector is None or (args.thing is None and args.pins is None):
        plugs = bench.plugs()[:40]
        data: dict[str, Any] = {
            "connectors": [
                {"ref": p.ref, "value": p.value[:60], "nets": p.nets[:12], "looks_like": p.likely}
                for p in plugs
            ],
            "ask": "which connector, and what plugs in",
        }
        return Outcome(f"This board has {len(plugs)} connectors with numbered pins.", data, where)
    try:
        found = await asyncio.to_thread(
            held, bench, args.connector, args.thing, args.pins, args.variant, args.side, args.gives
        )
    except ValueError as exc:
        raise ActionError(str(exc)) from None
    data = {
        "say": "Never promise that it fits. Say 'no fault found', and what was not compared.",
        "answer": ANSWER[found.state],
        "ask_which_variant": found.ask,
        "variants": [
            {
                "id": t.variant, "title": t.title, "answer": ANSWER[t.state], "headline": t.headline[:300],
                "reasons": [r.text[:300] for r in t.reasons[:12]], "more_reasons": max(0, len(t.reasons) - 12),
                "pins": [f"{p.number} {p.name}: {p.why}"[:120] for p in t.pairs if p.why] if t.state == "yes" else [],
                "not_compared": t.not_compared, "source": origin(t)[:300],
            }
            for t in found.tried
        ],
    }  # fmt: skip
    left = f" {found.tried[0].not_compared}" if found.state == "yes" else ""
    return Outcome(f"{said(found)}{left}", data, where)


def actions() -> dict[str, Action]:
    return {
        "does_it_fit": Action(
            DoesItFit,
            "Compares a cable, sensor, module or computer with a connector of the board: pin order, "
            "direction, voltage, TX and RX. It finds faults and does not promise a fit. Use it for 'does a Qwiic sensor fit J3?'. Costs nothing.",
            does_it_fit,
            free=True,
        )
    }
