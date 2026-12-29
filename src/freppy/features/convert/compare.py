from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import replace
from typing import Literal

import numpy as np
from pydantic import Field

from ...models import Model
from .lands import Hole, Land, boundary, distance, natural

EXACT = 0.002


class PadProof(Model):
    """The largest differences of one pad, in millimetres. None: nothing there to compare."""

    number: str
    copper: float | None = None
    hole: float | None = None
    problem: str = ""

    @property
    def worst(self) -> float:
        return max(self.copper or 0.0, self.hole or 0.0)


class Proof(Model):
    """What a second reader found in a written file."""

    status: Literal["exact", "differs", "not proven"]
    judge: str = ""
    reason: str = ""
    largest: float = 0
    pads: list[PadProof] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    renamed: dict[str, str] = Field(default_factory=dict)


def not_proven(reason: str) -> Proof:
    return Proof(status="not proven", reason=reason)


def hole_gap(a: Hole | None, b: Hole | None) -> float | None:
    if a is None and b is None:
        return None
    if a is None or b is None:
        return math.inf
    if a.round and b.round:
        return max(math.hypot(a.x - b.x, a.y - b.y), abs(a.width - b.width) / 2)
    return distance(boundary((((*a.loop,),),)), boundary((((*b.loop,),),)))


def _gap(a: Land, b: Land) -> float:
    if bool(a.regions) != bool(b.regions):
        return math.inf
    return distance(a.edge, b.edge) if a.regions else 0.0


def _far(a: Land, b: Land) -> float:
    far = math.dist(a.centre, b.centre)
    if a.hole and b.hole:
        far += math.hypot(a.hole.x - b.hole.x, a.hole.y - b.hole.y)
    return far + (bool(a.hole) != bool(b.hole)) + (a.sides != b.sides)


def _pairs(a: list[Land], b: list[Land]) -> list[tuple[Land, Land]]:
    ranked = sorted(
        ((_far(x, y), i, j) for i, x in enumerate(a) for j, y in enumerate(b)),
        key=lambda r: r[0],
    )
    used_a, used_b, found = set(), set(), []
    for _, i, j in ranked:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            found.append((i, j))
    return [(a[i], b[j]) for i, j in sorted(found)]


def _problem(a: Land, b: Land, openings: bool) -> str:
    if a.sides != b.sides:

        def say(s):
            return "/".join(sorted(s)) or "none"

        return f"copper on {say(b.sides)} instead of {say(a.sides)}"
    if a.hole and b.hole and a.plated != b.plated:
        return "the hole is " + ("not plated" if a.plated else "plated") + " in the file"
    if openings and a.openings != b.openings:
        lost, new = sorted(a.openings - b.openings), sorted(b.openings - a.openings)
        return " and ".join(
            f"{' '.join(n)} {what}" for n, what in ((lost, "missing"), (new, "added")) if n
        )
    return ""


def _one(a: Land, b: Land, openings: bool) -> PadProof:
    copper = _gap(a, b) if a.regions or b.regions else None
    return PadProof(
        number=a.number, copper=copper, hole=hole_gap(a.hole, b.hole),
        problem=_problem(a, b, openings),
    )  # fmt: skip


def _per_side(lands: list[Land]) -> list[Land]:
    """Copper on two sides without a hole is the same as two pads."""
    out = []
    for x in lands:
        split = [x] if x.hole or len(x.sides) < 2 else [
            replace(x, sides=frozenset([side])) for side in sorted(x.sides)]  # fmt: skip
        out += split
    return out


def _group(number: str, a: list[Land], b: list[Land], openings: bool) -> list[PadProof]:
    if len(a) != len(b):
        a, b = _per_side(a), _per_side(b)
    rows = [_one(x, y, openings) for x, y in _pairs(a, b)] if len(a) == len(b) else []
    if rows and all(r.worst <= EXACT and not r.problem for r in rows):
        return rows
    # Pads of one number may share copper, and a file may cut it differently.
    whole = _together(number, a, b)
    if whole.worst <= EXACT and not whole.problem:
        return [whole]
    if rows:
        return rows
    whole.problem = whole.problem or f"{len(b)} pads instead of {len(a)}"
    return [whole]


def _together(number: str, a: list[Land], b: list[Land]) -> PadProof:
    """All copper of one number per side, and its holes in any order."""

    def copper(lands: list[Land], side: str) -> np.ndarray:
        return boundary(tuple(r for x in lands if side in x.sides for r in x.regions))

    sides = sorted(frozenset().union(*(x.sides for x in a + b)))
    gaps = [distance(copper(a, s), copper(b, s)) for s in sides]
    old, new = ([Land(number, hole=x.hole, plated=x.plated) for x in lands if x.hole]
                for lands in (a, b))  # fmt: skip
    if len(old) != len(new):
        return PadProof(number=number, copper=max(gaps, default=None),
                        problem=f"{len(new)} holes instead of {len(old)}")  # fmt: skip
    pairs = _pairs(old, new)
    return PadProof(
        number=number, copper=max(gaps, default=None),
        hole=max((hole_gap(x.hole, y.hole) for x, y in pairs), default=None),
        problem="" if all(x.plated == y.plated for x, y in pairs) else "the plating differs",
    )  # fmt: skip


def _by_number(lands: list[Land]) -> dict[str, list[Land]]:
    found = defaultdict(list)
    for land in lands:
        found[land.number].append(land)
    return found


def _renames(old: dict, new: dict, missing: list[str], added: list[str]) -> dict[str, str]:
    found = {}
    for a in missing:
        for b in added:
            if (
                b not in found.values()
                and len(old[a]) == len(new[b])
                and all(
                    _gap(x, y) <= EXACT and (hole_gap(x.hole, y.hole) or 0) <= EXACT
                    for x, y in _pairs(old[a], new[b])
                )
            ):
                found[a] = b
                break
    return found


def compare(wanted: list[Land], got: list[Land], judge: str, *, openings: bool = False) -> Proof:
    """Pad by pad. Mask and paste pads without copper count only with `openings`."""
    if not openings:
        wanted = [x for x in wanted if x.regions and x.sides or x.hole]
        got = [x for x in got if x.regions and x.sides or x.hole]
    old, new = _by_number(wanted), _by_number(got)
    missing = sorted(set(old) - set(new), key=natural)
    added = sorted(set(new) - set(old), key=natural)
    renamed = _renames(old, new, missing, added)
    pads = []
    for number in sorted(old, key=natural):
        if number in new:
            pads += _group(number, old[number], new[number], openings)
        elif number in renamed:
            rows = _group(number, old[number], new[renamed[number]], openings)
            pads += [p.model_copy(update={"problem": f"now called {renamed[number]}"})
                     for p in rows]  # fmt: skip
        else:
            pads.append(PadProof(number=number, problem="missing in the file"))
    worst = max((p.worst for p in pads), default=0.0)
    fine = worst <= EXACT and not missing and not added and not any(p.problem for p in pads)
    # JSON has no infinity; the words say what is wrong with such a pad.
    for p in pads:
        if p.copper == math.inf or p.hole == math.inf:
            p.problem = p.problem or (
                "the hole differs" if p.hole == math.inf else "the copper differs"
            )
            p.copper = None if p.copper == math.inf else p.copper
            p.hole = None if p.hole == math.inf else p.hole
    return Proof(
        status="exact" if fine else "differs",
        judge=judge,
        largest=round(max((p.worst for p in pads), default=0.0), 6),
        pads=[p.model_copy(update={k: None if v is None else round(v, 6) for k, v in
                                   (("copper", p.copper), ("hole", p.hole))}) for p in pads],
        missing=[m for m in missing if m not in renamed],
        added=[a for a in added if a not in renamed.values()],
        renamed=renamed,
    )  # fmt: skip
