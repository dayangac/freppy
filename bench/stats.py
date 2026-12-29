"""Rerun variation and paired comparison. Projects, not faults, are the independent samples."""

from __future__ import annotations

import random
from statistics import mean, stdev


def spread(values: list[float]) -> float | None:
    return stdev(values) if len(values) > 1 else None


def ratio_gap(
    a: dict[str, tuple[int, int]], b: dict[str, tuple[int, int]], draws: int = 10_000
) -> dict[str, float | int] | None:
    """Difference of two pooled ratios, with a 95% interval from resampling clusters. The inputs map a
    cluster to (part, whole). Draws in which one side has no whole are left out."""

    def gap(names: list[str]) -> float | None:
        (pa, wa), (pb, wb) = (
            [sum(x.get(n, (0, 0))[i] for n in names) for i in (0, 1)] for x in (a, b)
        )
        return pa / wa - pb / wb if wa and wb else None

    names = sorted(a.keys() | b.keys())
    whole = gap(names)
    if whole is None:
        return None
    rng = random.Random(0)
    drawn = (gap(rng.choices(names, k=len(names))) for _ in range(draws))
    gaps = sorted(g for g in drawn if g is not None)
    return {
        "difference": whole,
        "low": gaps[int(len(gaps) * 0.025)],
        "high": gaps[max(int(len(gaps) * 0.975) - 1, 0)],
        "clusters": len(names),
    }


def paired(
    a: dict[str, float], b: dict[str, float], cluster: dict[str, str], draws: int = 10_000
) -> dict[str, float | int] | None:
    """Mean of a minus b over shared items, with a 95% interval from resampling clusters."""
    shared = sorted(a.keys() & b.keys())
    if not shared:
        return None
    groups: dict[str, list[float]] = {}
    for item in shared:
        groups.setdefault(cluster[item], []).append(a[item] - b[item])
    pools = list(groups.values())
    rng = random.Random(0)
    means = sorted(
        mean(x for pool in rng.choices(pools, k=len(pools)) for x in pool) for _ in range(draws)
    )
    diffs = [a[i] - b[i] for i in shared]
    return {
        "difference": mean(diffs),
        "low": means[int(draws * 0.025)],
        "high": means[int(draws * 0.975) - 1],
        "better": sum(d > 0 for d in diffs),
        "worse": sum(d < 0 for d in diffs),
        "items": len(shared),
        "clusters": len(pools),
    }
