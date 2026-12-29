from __future__ import annotations

import asyncio
from typing import Any

from pydantic import Field

from ...author.ampacity import heavy_pins, thin_copper
from ...author.copper import WIRE_LINK
from ...author.saved import read_plan
from ...author.toolkit import Toolkit
from ...checks.names import is_ground
from ...engine.builds import _copper_layers
from ...engine.outlines import measured
from ...models import Build, Design, Machine, Model
from .edits import needed_amps, size_text
from .model import BoardPlan

ROOM_MM = 0.05


class Row(Model):
    line: str
    planned: str
    built: str
    same: bool
    note: str = ""


class Built(Model):
    build_id: str
    finished: bool
    board: bool
    rows: list[Row] = Field(default_factory=list)

    @property
    def differences(self) -> int:
        return sum(not r.same for r in self.rows)


async def planned_and_built(engine: Any, plan: BoardPlan) -> Built | None:
    """What came of an approved plan, or None if nothing was built from it."""
    if not plan.build_id:
        return None
    builds = engine.builds
    build = builds.get(plan.build_id)
    if not build.finished:
        return Built(build_id=build.id, finished=False, board=False)
    if not build.best:
        return Built(build_id=build.id, finished=True, board=False, rows=[_cost(plan, build)])
    design = await asyncio.to_thread(builds.design, build.id, build.best)
    saved = builds._store(build.id).load_plan()
    machine = builds.machine_of(build.id, design)
    rows = await asyncio.to_thread(_rows, plan, design, saved, machine)
    return Built(build_id=build.id, finished=True, board=True, rows=[*rows, _cost(plan, build)])


def _rows(
    plan: BoardPlan, design: Design, saved: dict[str, Any] | None, machine: Machine
) -> list[Row]:
    return [
        _size(plan, design), _layers(plan, design), *_parts(plan, design),
        *_copper(plan, design, saved, machine),
    ]  # fmt: skip


def _size(plan: BoardPlan, design: Design) -> Row:
    edge, b = measured(design), plan.board
    if edge is None:
        return Row(line="Size", planned=size_text(plan), built="unknown", same=False)
    built = f"{edge.width:g} x {edge.height:g} mm"
    if edge.shape == "circle":
        built = f"{edge.width:g} mm across"
    want = sorted((b.outline.width, b.outline.height) if b.outline else (b.width, b.height))
    have = sorted((edge.width, edge.height or edge.width))
    free = not all(want) or (b.outline and b.outline.shape not in ("rect", "circle"))
    if free:
        same = True
    elif b.size_is == "at most" and not b.outline:
        same = all(h <= w + ROOM_MM for h, w in zip(have, want, strict=True))
    else:
        same = all(abs(h - w) <= ROOM_MM for h, w in zip(have, want, strict=True))
    return Row(line="Size", planned=size_text(plan), built=built, same=same)


def _layers(plan: BoardPlan, design: Design) -> Row:
    built = _copper_layers(design.board)
    return Row(line="Layers", planned=str(plan.board.layers), built=str(built),
               same=built == plan.board.layers)  # fmt: skip


def _parts(plan: BoardPlan, design: Design) -> list[Row]:
    want = {p.ref: p for p in plan.parts if p.value}
    swaps = {
        q.about.partition(":")[2]: q.swap["value"] for q in plan.questions if q.swap and not q.answer
    }
    have = {p.ref: p.value or "" for p in design.parts if p.value != WIRE_LINK}
    links = sum(p.value == WIRE_LINK for p in design.parts)
    rows = [
        Row(line="Parts", planned=str(len(want)), built=str(len(have)), same=len(want) == len(have))
    ]
    for ref in sorted(want.keys() | have.keys()):
        planned = swaps.get(ref) or (want[ref].value if ref in want else "")
        built = have.get(ref, "")
        if planned != built:
            note = "" if ref in want and ref in have else "added" if ref in have else "left out"
            rows.append(Row(line=ref, planned=planned or "not planned", built=built or "not there",
                            same=False, note=note))  # fmt: skip
    if links:
        rows.append(Row(line="Wire links", planned="not planned", built=str(links), same=False,
                        note="to be soldered by hand"))  # fmt: skip
    return rows


def _copper(
    plan: BoardPlan, design: Design, saved: dict[str, Any] | None, machine: Machine
) -> list[Row]:
    """Whether the finished copper carries each current of the plan, judged anew."""
    rows = []
    try:
        circuit = read_plan(saved, machine).plan if saved else None
    except ValueError:
        circuit = None
    pins = {n.name: {x.ref for x in n.nodes} for n in design.nets}
    thin: dict[str, str] | None = None
    if circuit:
        found = thin_copper(circuit, design, machine, Toolkit())
        thin = {f.locations[0].net: f.title for f in found if f.locations}
    for s in plan.supplies:
        amps = needed_amps(plan, s)
        if not amps or s.flow == "inside":
            continue
        near = [n for n in circuit.nets if pins.get(n, set()) & set(s.at)] if circuit else []
        nets = [
            n for n in near
            if not is_ground(n) and circuit.currents.get(n, 0) >= amps - 1e-9
        ]  # fmt: skip
        # With one end the copper rule has nothing to judge.
        judged = all(len({r for r, _ in heavy_pins(circuit, n)}) > 1 for n in nets)
        planned = f"{amps:g} A"
        if thin is None or not nets or not judged:
            rows.append(Row(line=s.name, planned=planned, built="unknown", same=False,
                            note="not checked"))  # fmt: skip
            continue
        bad = [thin[n] for n in near if n in thin]
        rows.append(Row(line=s.name, planned=planned, same=not bad,
                        built=bad[0] if bad else f"copper carries {planned}"))  # fmt: skip
    return rows


def _cost(plan: BoardPlan, build: Build) -> Row:
    e = plan.estimate
    if e.usual_usd is None or build.usage.unpriced:
        used = build.usage.input_tokens + build.usage.output_tokens
        return Row(line="Cost", planned="price unknown", same=True, note="Not compared",
                   built=f"{build.usage.price()}, {build.usage.calls} calls, {used:,} tokens")  # fmt: skip
    within = build.usage.cost_usd <= e.limit_usd + 0.005
    return Row(
        line="Cost", planned=f"about ${e.usual_usd:.2f}, limit ${e.limit_usd:.2f}",
        built=f"${build.usage.cost_usd:.2f}", same=within,
        note="Within the limit" if within else "Above the limit",
    )  # fmt: skip
