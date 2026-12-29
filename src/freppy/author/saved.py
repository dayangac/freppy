from __future__ import annotations

import json
import math
import re
from typing import Any, Literal

from pydantic import Field, ValidationError

from ..models import Finding, Layers, Machine, Model, Outline
from .plan import NET, REF, Plan, check_ideas
from .schemas import Idea

MAX_BYTES = 8_000_000
MAX_PARTS, MAX_PADS = 200, 5000
_SOURCE = re.compile(r"[\w.+\- ,()]{1,80}:[\w.+\- ,()]{1,160}")


class SavedPlan(Model):
    """All that a layout needs, as `on_plan` gives it and `relayout` takes it back."""

    version: Literal[1] = 1
    plan: Plan
    ideas: list[Idea] = Field(min_length=1, max_length=12)
    findings: list[Finding] = Field(max_length=2000)
    outline: Outline
    layers: Layers


def _numbers(value: Any):
    if isinstance(value, float | int) and not isinstance(value, bool):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)


def read_plan(data: Any, machine: Machine) -> SavedPlan:
    """The saved plan, checked as text from anywhere. Raises ValueError."""
    if not isinstance(data, dict):
        raise ValueError("a saved plan must be a JSON object")  # noqa: TRY004
    try:
        if len(json.dumps(data)) > MAX_BYTES:
            raise ValueError("the saved plan is too large")
        saved = SavedPlan.model_validate(data)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise ValueError(f"the saved plan is not valid at {where}: {first['msg']}") from None
    except (TypeError, RecursionError) as e:
        raise ValueError(f"the saved plan is not JSON: {e}") from None
    plan = saved.plan
    if not 0 < len(plan.parts) <= MAX_PARTS:
        raise ValueError(f"the saved plan has {len(plan.parts)} parts")
    if sum(len(p.shape.pads) for p in plan.parts) > MAX_PADS:
        raise ValueError("the saved plan has too many pads")
    shapes = [p.shape.model_dump(mode="json") for p in plan.parts]
    if any(not math.isfinite(n) or abs(n) > 10_000 for n in _numbers(shapes)):
        raise ValueError("the saved plan has sizes that are not finite or far too large")
    refs = [p.ref for p in plan.parts]
    if len(set(refs)) != len(refs) or not all(REF.fullmatch(r) for r in refs):
        raise ValueError("the saved plan has part names that are repeated or not allowed")
    for part in plan.parts:
        if not _SOURCE.fullmatch(part.source):
            raise ValueError(f"{part.ref}: {part.source[:80]!r} is not a library footprint")
    pins = {(p.ref, n) for p in plan.parts for n in p.numbers}
    used = [pin for net in plan.nets.values() for pin in net]
    if any(not NET.fullmatch(name) for name in plan.nets):
        raise ValueError("the saved plan has net names that are not allowed")
    if len(set(used)) != len(used) or not set(used) | set(plan.no_connect) <= pins:
        raise ValueError("the saved plan has nets with repeated or unknown pins")
    if machine.max_layers == 1:
        for idea in saved.ideas:
            idea.rules = [r for r in idea.rules if r.kind != "bottom"]
    wishes = [
        Idea(name="wish", rationale="", rules=[r for r in w.rules if r.kind != "bottom"])
        for w in plan.wishes
    ]
    if any(i.partition(".")[0] not in refs for w in plan.wishes for r in w.rules for i in r.items):
        raise ValueError("the saved plan has a layout rule for an unknown part")
    if wrong := check_ideas(plan, [*saved.ideas, *wishes], machine):
        raise ValueError(f"the saved plan has a layout rule that does not work: {wrong[0]}")
    return saved
