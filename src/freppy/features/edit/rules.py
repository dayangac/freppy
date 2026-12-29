from __future__ import annotations

import math
from dataclasses import dataclass, field

from ...author.edge import depth
from ...author.schemas import Rule
from ...author.toolkit import edge_room
from ...machine.shapes import Shape, close_pairs
from ...models import Finding, Location, Severity
from .context import Context
from .state import State

LAYER = frozenset(["any"])
# Placement on a grid moves things by less than this.
SLACK = 0.05
FAR = 1000.0


def _apart(state: State, a: str, b: str) -> float:
    """Free space between what two parts cover."""
    fa, fb = state.frames[a], state.frames[b]
    one = [Shape("a", None, tuple(loop), 0.0, LAYER) for loop in fa.loops_at(state.place(a))]
    two = [Shape("b", None, tuple(loop), 0.0, LAYER) for loop in fb.loops_at(state.place(b))]
    found = close_pairs([*one, *two], FAR, lambda x, y: x.kind != y.kind)
    return max(0.0, min((d for *_, d in found), default=FAR))


def _pin(state: State, name: str) -> tuple[float, float]:
    ref, _, pin = name.partition(".")
    if pin:
        for pad in state.board.pads:
            if pad.ref == ref and pad.number == pin:
                return pad.x, pad.y
    return _middle(state, ref)


def _middle(state: State, ref: str) -> tuple[float, float]:
    x0, y0, x1, y1 = state.frames[ref].box_at(state.place(ref))
    return (x0 + x1) / 2, (y0 + y1) / 2


def _from_side(state: State, ref: str, side: str) -> float:
    xs, ys = zip(*state.board.outline[0], strict=True)
    box = state.frames[ref].box_at(state.place(ref))
    return {
        "left": box[0] - min(xs), "right": max(xs) - box[2],
        "top": box[1] - min(ys), "bottom": max(ys) - box[3],
    }[side]  # fmt: skip


@dataclass
class Wish:
    """One rule of the plan with the value it had at first; that board was accepted with it."""

    rule: Rule
    text: str
    limit: float
    least: bool = False
    edge: str = ""
    refs: list[str] = field(default_factory=list)


def _measure(state: State, wish: Wish) -> float:
    rule, refs = wish.rule, wish.refs
    if rule.kind == "apart":
        return _apart(state, *refs)
    if rule.kind == "near":
        if any("." in i for i in rule.items):
            return math.dist(*(_pin(state, i) for i in rule.items))
        return _apart(state, *refs)
    if rule.kind in ("edge", "corner"):
        return max(_from_side(state, refs[0], s) for s in wish.edge.split("-"))
    if rule.kind in ("row", "column"):
        axis = 1 if rule.kind == "row" else 0
        along = [_middle(state, r)[axis] for r in refs]
        return max(along) - min(along)
    if rule.kind == "group":
        spots = [_middle(state, r) for r in refs]
        return max(math.dist(a, b) for a in spots for b in spots)
    if rule.kind == "fixed":
        return math.dist(_middle(state, refs[0]), (rule.x, rule.y))
    return float(state.place(refs[0]).side != "bottom")


def _stated(rule: Rule, edge: str, state: State, ref: str, ctx: Context) -> float:
    if rule.kind == "apart":
        return rule.distance
    if rule.kind in ("edge", "corner"):
        x0, y0, x1, y1 = state.frames[ref].box
        room = max(rule.distance, edge_room(ctx.machine) + 0.5)
        loop = state.board.outline[0]
        return room + max(depth(loop, s, max(x1 - x0, y1 - y0)) for s in edge.split("-"))
    if rule.kind == "near":
        return max(rule.distance, 0.3)
    if rule.kind == "group":
        return max(rule.distance, 1)
    return 0.0


def _text(rule: Rule, item: str) -> str:
    a = rule.items[0]
    if rule.kind == "apart":
        return f"{a} at least {rule.distance:g} mm from {rule.items[1]}"
    if rule.kind == "near":
        return f"{a} close to {rule.items[1]}"
    if rule.kind == "edge":
        return f"{item} at the {rule.edge} edge"
    if rule.kind == "corner":
        return f"{item} in the {rule.edge.replace('-', ' ')} corner"
    if rule.kind == "fixed":
        return f"{a} at {rule.x:g}, {rule.y:g} mm"
    if rule.kind == "bottom":
        return f"{item} on the bottom"
    names = ", ".join(rule.items)
    return f"{names} close together" if rule.kind == "group" else f"{names} in one {rule.kind}"


def wishes_of(state: State, ctx: Context) -> list[Wish]:
    """The placement rules of the plan, each no stricter than the first board already is."""
    if ctx.idea is None:
        return []
    found = []
    for rule in ctx.idea.rules:
        refs = [i.partition(".")[0] for i in rule.items]
        if any(r not in state.frames for r in refs):
            continue
        single = rule.kind in ("edge", "corner", "bottom")
        for own in [[r] for r in refs] if single else [refs]:
            wish = Wish(rule, _text(rule, own[0]), 0, rule.kind == "apart", rule.edge, own)
            stated, now = _stated(rule, rule.edge, state, own[0], ctx), _measure(state, wish)
            wish.limit = min(stated, now) if wish.least else max(stated, now)
            found.append(wish)
    return found


def _off(state: State, wish: Wish) -> tuple[float, float]:
    """The value now, and how far it is beyond its limit."""
    now = _measure(state, wish)
    return now, wish.limit - now if wish.least else now - wish.limit


def excess(state: State, wishes: list[Wish]) -> float:
    return sum(max(0.0, _off(state, w)[1] - SLACK) for w in wishes)


def broken(state: State, wishes: list[Wish]) -> list[Finding]:
    found = []
    for n, wish in enumerate(wishes):
        if any(r not in state.frames for r in wish.refs):
            continue
        now, off = _off(state, wish)
        if off <= SLACK:
            continue
        if wish.rule.kind == "bottom":
            detail = "It is on the top now."
        elif wish.least:
            detail = f"They are {now:.1f} mm apart now."
        else:
            detail = f"It is {now:.1f} mm now; up to {wish.limit:.1f} mm is fine."
        found.append(
            Finding(
                id=f"edit.rule-{n}", rule="edit.rule",
                severity=Severity.error if wish.rule.must else Severity.warning,
                title=wish.text, detail=detail,
                locations=[Location(ref=r) for r in wish.refs],
            )
        )  # fmt: skip
    return found
