from __future__ import annotations

import math
from collections import defaultdict

from ...author.edge import body, size_of
from ...author.plan import Plan, box, leaded, part_area, size_problem
from ...models import Design, Finding, Machine, Pad
from .model import Cause

FULL = 0.6


def _size(plan: Plan) -> str:
    return f"{plan.width:g} x {plan.height:g} mm"


def _where(plan: Plan, design: Design | None, refs: list[str]) -> tuple[float, float] | tuple[None, None]:
    boxes = [
        body(plan.part(r), p.placement) for r in refs
        if design and plan.part(r) and (p := design.part(r)) and p.placement
    ]  # fmt: skip
    if not boxes:
        return None, None
    x0, y0, x1, y1 = boxes[0]
    return round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2)


def room_cause(plan: Plan, machine: Machine, design: Design | None, findings: list[Finding]) -> Cause | None:
    """What does not fit on the board, if parts found no place at all."""
    fixed = plan.size_fixed or plan.size_limit
    if fixed and (longer := _too_long(plan)):
        ref, wide, high = longer
        x, y = _where(plan, design, [ref])
        return Cause(
            kind="room", title=f"{ref} does not fit on the board of {_size(plan)}",
            detail=f"It takes {wide:.1f} x {high:.1f} mm with the room it needs around it.",
            refs=[ref], x=x, y=y,
        )  # fmt: skip
    faults = [f for f in findings if f.rule == "author.placement"]
    known = size_problem(plan, machine) if fixed else ""
    if not faults and not known:
        return None
    refs = _refs(plan, faults)
    x, y = _where(plan, design, refs)
    need, room = part_area(plan), plan.space()
    near = f" The nearest try: {faults[0].title.rstrip('.')}." if faults else ""
    if fixed and (known or need > FULL * room * _sides(plan, machine)):
        share = f"They take {need:.0f} mm2 with the room around them, and the board has {room:.0f} mm2"
        sides = " on each side" if _sides(plan, machine) > 1 else ""
        return Cause(
            kind="room", title=f"The board of {_size(plan)} is too small for its parts",
            detail=f"{share}{sides}.{near}", refs=refs, x=x, y=y,
        )  # fmt: skip
    if fixed:
        title = f"No place for all parts was found on {_size(plan)} that keeps the placement wishes"
    else:
        title = "No place for all parts was found that keeps the placement wishes"
    return Cause(kind="room", title=title, detail=near.strip(), refs=refs, x=x, y=y)


def pitch_cause(plan: Plan, machine: Machine) -> Cause | None:
    """A part whose own pads lie closer together than this machine can cut."""
    need = max(machine.min_gap, machine.tool_diameter or 0)
    for part in plan.parts:
        pads = [p for p in part.shape.pads if p.number and p.net is None and any("Cu" in n for n in p.layers)]
        found = [
            (_between(a, b), a, b) for k, a in enumerate(pads) for b in pads[k + 1 :]
            if a.number != b.number and set(a.layers) & set(b.layers)
        ]  # fmt: skip
        gap, a, b = min(found, key=lambda f: f[0], default=(need, None, None))
        if gap < need - 1e-3:
            return Cause(
                kind="rule", title=f"{machine.name} cannot make the pads of {part.ref}",
                detail=f"Pads {a.number} and {b.number} are {gap:.2f} mm apart, and the machine needs "
                f"{need:.2f} mm. It takes another part or another machine.",
                refs=[part.ref],
            )  # fmt: skip
    return None


def _between(a: Pad, b: Pad) -> float:
    """Free space between two pads as upright boxes; a turned pad counts as its smaller side."""
    def half(p: Pad) -> tuple[float, float]:
        turn = round(p.rotation) % 180
        if turn == 90:
            return p.height / 2, p.width / 2
        return (p.width / 2, p.height / 2) if turn == 0 else (min(p.width, p.height) / 2,) * 2

    (aw, ah), (bw, bh) = half(a), half(b)
    dx, dy = max(0.0, abs(a.x - b.x) - aw - bw), max(0.0, abs(a.y - b.y) - ah - bh)
    return math.hypot(dx, dy)


def _sides(plan: Plan, machine: Machine) -> int:
    through = part_area(plan.model_copy(update={"parts": [p for p in plan.parts if leaded(p)]}))
    return 1 if machine.max_layers == 1 or through > part_area(plan) / 2 else 2


def _too_long(plan: Plan) -> tuple[str, float, float] | None:
    for part in plan.parts:
        x0, y0, x1, y1 = box(part)
        a, b = x1 - x0, y1 - y0
        if min(a, b) > min(plan.width, plan.height) or max(a, b) > max(plan.width, plan.height):
            return part.ref, a, b
    return None


def _refs(plan: Plan, faults: list[Finding]) -> list[str]:
    """The parts that the solver names, those with the most trouble first."""
    count: dict[str, int] = defaultdict(int)
    for f in faults:
        words = f.title.replace(",", " ").replace(".", " ").split()
        for part in plan.parts:
            count[part.ref] += part.ref in words
    return sorted((r for r in count if count[r]), key=lambda r: (-count[r], r))[:6]


def now_size(design: Design) -> tuple[float, float]:
    return size_of(design.board.outline[0])
