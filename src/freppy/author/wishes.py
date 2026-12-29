from __future__ import annotations

import itertools
import math
import re

from ..models import Design, Finding, Severity
from .edge import body
from .errors import finding
from .labels import _pad_box
from .plan import Plan, resolve_pin
from .schemas import Rule

# What a reader takes "next to" and "at the edge" to mean, in mm.
NEXT_TO, AT_EDGE = 3.0, 2.0
LINE = 0.5
_MM = re.compile(r"\d\s*(?:mm|millimet)", re.IGNORECASE)
Box = tuple[float, float, float, float]


def _gap(a: Box, b: Box) -> float:
    dx, dy = max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)
    return math.hypot(dx, dy)


def _box(plan: Plan, design: Design, item: str) -> Box:
    """The body of a part, or the pads of the pin that was named."""
    ref, dot, _ = item.partition(".")
    if dot:
        pins = {n for _, n in resolve_pin({p.ref: p for p in plan.parts}, item)[0]}
        boxes = [_pad_box(p) for p in design.board.pads if p.ref == ref and p.number in pins]
        if boxes:
            x0, y0, x1, y1 = zip(*boxes, strict=True)
            return min(x0), min(y0), max(x1), max(y1)
    return body(plan.part(ref), design.part(ref).placement)


def _to_edge(box: Box, edge: list[tuple[float, float]], side: str) -> float:
    """Free board between a part and the edge on that side; negative if the part hangs over."""
    x0, y0, x1, y1 = box
    flat = side in ("top", "bottom")
    low, high = (x0, x1) if flat else (y0, y1)
    found = []
    for (ax, ay), (bx, by) in zip(edge, [*edge[1:], edge[0]], strict=True):
        a, b = ((ax, ay), (bx, by)) if flat else ((ay, ax), (by, bx))
        if a[0] == b[0]:
            continue
        # The edge beside the part, at both ends of the stretch they share.
        for at in (max(low, min(a[0], b[0])), min(high, max(a[0], b[0]))):
            if min(a[0], b[0]) <= at <= max(a[0], b[0]) and low <= at <= high:
                found.append(a[1] + (b[1] - a[1]) * (at - a[0]) / (b[0] - a[0]))
    if not found:
        return math.inf
    if side in ("left", "top"):
        return (x0 if side == "left" else y0) - min(found)
    return max(found) - (x1 if side == "right" else y1)


def _measure(plan: Plan, design: Design, rule: Rule, named: bool) -> list[tuple[bool, str]]:
    """Each thing the rule asks for: whether the board has it, and the measured words."""
    items = rule.items
    # The writer's own number may not loosen a wish that names none.
    allowed = rule.distance if named else 0
    boxes = {i: _box(plan, design, i) for i in items}
    if rule.kind in ("near", "apart"):
        a, b = items[:2]
        gap = round(_gap(boxes[a], boxes[b]), 1)
        said = f"{a} to {b} {gap:g} mm"
        if rule.kind == "near":
            return [(gap <= max(allowed, NEXT_TO), said)]
        met = gap >= round(rule.distance, 1)
        return [(met, said if met else f"{said} of {rule.distance:g} mm")]
    if rule.kind == "group":
        # Every part needs a chain of short steps to all others.
        inside, left, steps = [items[0]], list(items[1:]), [0.0]
        while left:
            step, one = min((_gap(boxes[i], boxes[o]), o) for i in inside for o in left)
            steps.append(step)
            inside.append(one)
            left.remove(one)
        widest = round(max(steps), 1)
        said = f"largest gap in the group {', '.join(items)} {widest:g} mm"
        return [(widest <= max(allowed, NEXT_TO), said)]
    if rule.kind in ("edge", "corner"):
        found = []
        for i, side in itertools.product(items, rule.edge.split("-")):
            away = _to_edge(boxes[i], design.board.outline[0], side)
            if math.isinf(away):
                found.append((False, f"{i} has no {side} edge beside it"))
                continue
            away = round(away, 1) + 0.0
            over = f"{i} reaches {-away:g} mm over the {side} edge"
            said = over if away < 0 else f"{i} to the {side} edge {away:g} mm"
            found.append((away <= max(allowed, AT_EDGE), said))
        return found
    if rule.kind in ("row", "column"):
        k = 1 if rule.kind == "row" else 0
        middles = [(b[k] + b[k + 2]) / 2 for b in boxes.values()]
        off = round(max(middles) - min(middles), 1)
        return [(off <= LINE, f"{', '.join(items)} are {off:g} mm off one {rule.kind}")]
    at = design.part(items[0]).placement
    if rule.kind == "bottom":
        sides = {i: design.part(i.partition(".")[0]).placement.side for i in items}
        return [(s == "bottom", f"{i} is on the {s}") for i, s in sides.items()]
    x0, y0 = (min(p[k] for p in design.board.outline[0]) for k in (0, 1))
    box = boxes[items[0]]
    x, y = (box[0] + box[2]) / 2 - x0, (box[1] + box[3]) / 2 - y0
    return [
        (math.hypot(x - rule.x, y - rule.y) <= LINE or math.hypot(at.x - x0 - rule.x, at.y - y0 - rule.y) <= LINE,
         f"{items[0]} sits at x {x:.1f}, y {y:.1f} mm")
    ]  # fmt: skip


def measured(plan: Plan, design: Design) -> list[Finding]:
    """Every placement wish with what the finished board has."""
    found = []
    for n, wish in enumerate(plan.wishes):
        named = bool(_MM.search(wish.text))
        seen, pairs = [], {}
        for rule in wish.rules:
            got = _measure(plan, design, rule, named)
            seen += got
            if rule.kind == "near":
                pairs.setdefault(frozenset(i.partition(".")[0] for i in rule.items), []).extend(got)
        missed = [said for met, said in seen if not met]
        # A small part cannot sit by two far pins of one chip, so one of them is part of the wish.
        half = {s for p in pairs.values() if any(m for m, _ in p) for m, s in p if not m}
        partly = bool(wish.unmet) or bool(half)
        if not seen:
            word, first = "not measured", []
        elif set(missed) - half:
            word, first = "not met", missed
        else:
            word = "met in part" if partly else "met"
            first = [*missed, *(said for met, said in seen if met)]
        more = f", {len(first) - 2} more" if len(first) > 2 else ""
        note = f" ({'; '.join(first[:2])}{more})" if first else ""
        detail = f"Wish: {wish.text}"
        if seen:
            detail += f" Measured between the outlines of the parts: {'; '.join(s for _, s in seen)}."
        else:
            detail += " No distance stands for this wish, so look at the board."
        found.append(
            finding(
                "author.placement-wish", f"Placement {word}{note}: {wish.text}"[:200], detail,
                Severity.warning if word == "not met" else Severity.info, key=str(n), is_gap=not seen,
            )
        )  # fmt: skip
    return found
