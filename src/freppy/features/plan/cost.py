from __future__ import annotations

import json
import math
from functools import cache
from importlib.resources import files
from statistics import median
from typing import Any

from pydantic import ValidationError

from ...engine.budget import limits_for
from ...models import BuildConfig, EventType, Usage
from .model import Estimate

NEAREST = 12
LOW_LIMIT_USD = 0.5
MOST_BUILDS = 60


@cache
def measured() -> dict[str, Any]:
    """Builds that were really paid for, with the model that did them."""
    return json.loads(files(__package__).joinpath("measured.json").read_text(encoding="utf-8"))


def own_builds(engine: Any, model: str) -> list[dict[str, Any]]:
    """The same numbers from finished builds of this workspace."""
    found = []
    for build in engine.builds.listing()[:MOST_BUILDS]:
        if build.parent or not build.finished or not build.usage.calls or build.usage.unpriced:
            continue
        if build.config.model != model or build.config.jobs:
            continue
        try:
            row = _row(engine, build)
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            continue
        if row:
            found.append(row)
    return found


def _row(engine: Any, build: Any) -> dict[str, Any] | None:
    told = [e.data for e in engine.builds.events(build.id) if e.type == EventType.author]
    calls = [d for d in told if d.get("type") == "model_finished"]
    parts = next((len(d["parts"]) for d in told if d.get("type") == "parts"), None)
    # A resumed build repeats steps without paying, which would make it look slow or cheap.
    if not parts or sum(d.get("type") == "build_started" for d in told) != 1:
        return None
    first = [d for d in calls if d["step"] == "spec"]
    return {
        "parts": parts,
        "cost_usd": build.usage.cost_usd,
        "plan_usd": sum(d["usage"]["cost_usd"] for d in first),
        "calls": build.usage.calls,
        "tokens": build.usage.input_tokens + build.usage.output_tokens,
        "plan_tokens": sum(
            d["usage"]["input_tokens"] + d["usage"]["output_tokens"] for d in first
        ),
        "seconds": build.finished - build.created,
        "plan_seconds": sum(d["seconds"] for d in first),
        "model_seconds": sum(d["seconds"] for d in calls),
        "layouts": max(len(build.candidates), build.config.candidates),
        "ended": "board" if build.best else "no board",
        "planned": not first,
    }


def _spread(values: list[float]) -> tuple[float, float]:
    return min(values), max(values)


def nearest(rows: list[dict[str, Any]], parts: int) -> list[dict[str, Any]]:
    """The builds with the most similar number of parts, which decides most of the cost."""
    return sorted(rows, key=lambda r: abs(math.log(r["parts"] / max(parts, 1))))[:NEAREST]


def limit_for(usual_high: float | None, left: float | None) -> float:
    """About twice what a dear build costs, but no more than the chat may still spend."""
    want = max(LOW_LIMIT_USD, math.ceil((usual_high or 0.5) * 2 * 4) / 4)
    return round(want if left is None else min(want, left), 2)


def estimate(
    parts: int, config: BuildConfig, rows: list[dict[str, Any]], *, left: float | None = None,
    unpriced: bool = False, limit: float | None = None,
) -> Estimate:  # fmt: skip
    """What the rest of a build usually takes. The plan itself is already paid."""
    base = measured()
    own = [r for r in rows if r["parts"]]
    same = config.model == base["model"] and not config.jobs
    # Builds with another model still say something about calls and tokens, not about money.
    pool = [*own, *(base["builds"] if same or len(own) < 5 else [])]
    near = nearest(pool, parts)
    rest = [r["cost_usd"] - r["plan_usd"] for r in near]
    know_price = not unpriced and (same or len(own) >= 5)
    low, high = _spread(rest)
    calls = _spread([r["calls"] - (not r.get("planned")) for r in near])
    tokens = _spread([r["tokens"] - r["plan_tokens"] for r in near])
    # A build that broke off early says nothing about how long a board takes.
    whole = [r for r in near if r["ended"] == "board"] or near
    waits = [r["model_seconds"] - r["plan_seconds"] for r in whole]
    tries = [
        max(r["seconds"] - r["model_seconds"], 0) * config.candidates / r["layouts"] for r in whole
    ]
    quick, slow = _spread(waits), _spread(tries)
    dearest = max(r["cost_usd"] / max(r["calls"], 1) for r in pool)
    most_calls, most_tokens = limits_for(
        Usage(unpriced=int(unpriced)), config.max_calls, config.max_tokens
    )
    return Estimate(
        builds=len(near), model=config.model, same_model=know_price, unpriced=unpriced,
        usual_usd=round(median(rest), 3) if know_price else None,
        low_usd=round(low, 3) if know_price else None,
        high_usd=round(high, 3) if know_price else None,
        limit_usd=limit if limit is not None else limit_for(high if know_price else None, left),
        over_usd=round(max(base["dearest_call_usd"], dearest), 2),
        calls=(int(calls[0]), int(calls[1])), tokens=(int(tokens[0]), int(tokens[1])),
        limit_calls=most_calls, limit_tokens=most_tokens,
        seconds=(round(quick[0] + slow[0]), round(quick[1] + slow[1])),
    )  # fmt: skip
