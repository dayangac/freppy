from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ...models import Design, PartFacts, RunStatus
from ..source import Source, load_source

if TYPE_CHECKING:
    from ...engine import Engine


async def stored_facts(engine: Engine, design: Design) -> dict[str, PartFacts]:
    """Datasheet facts that an earlier check left in the cache. Reads no new datasheet."""
    from ...engine.cache import user_cache
    from ...review.facts import DatasheetError, Purse, _part_facts

    cache = engine.root / ".freppy" / "cache"

    async def one(part) -> PartFacts | None:
        try:
            # read=False returns before the purse or a model is used.
            found = await _part_facts(design, part, Purse(None, 0), cache, user_cache(), [], False)  # type: ignore[arg-type]
        except (DatasheetError, OSError, ValueError, RuntimeError):
            return None
        return found[0]

    parts = [p for p in design.parts if not p.dnp and len(p.pins) > 2]
    found = await asyncio.gather(*(one(p) for p in parts))
    return {p.ref: f for p, f in zip(parts, found, strict=True) if f}


async def design_and_facts(engine: Engine, source: Source) -> tuple[Design, dict[str, PartFacts]]:
    design = await load_source(engine, source)
    if source.run_id is not None:
        return design, await asyncio.to_thread(engine.facts, source.run_id)
    facts = await stored_facts(engine, design)
    if source.design_path is not None:
        same = [
            r
            for r in engine.list_runs()
            if r.design_path == source.design_path
            and r.status in {RunStatus.passed, RunStatus.failed}
        ]
        for run in sorted(same, key=lambda r: r.created, reverse=True)[:1]:
            # A part may have changed since that check.
            old = await asyncio.to_thread(engine.facts, run.id)
            before = await asyncio.to_thread(engine.design, run.id, "original")
            for ref, fact in old.items():
                now, then = design.part(ref), before.part(ref)
                if (
                    now
                    and then
                    and (now.mpn, now.value, now.footprint)
                    == (then.mpn, then.value, then.footprint)
                ):
                    facts.setdefault(ref, fact)
    return design, facts


def key_of(engine: Engine, source: Source) -> str:
    """Which board a person holds: a file and the check of it are the same one."""
    if source.build_id is not None:
        return f"build:{source.build_id}:{source.candidate_id}"
    if source.run_id is not None:
        run = engine.get(source.run_id)
        if source.version == "repaired":
            return f"run:{run.id}:repaired"
        return f"design:{run.design_path}"
    return f"design:{engine.resolve_design(source.design_path).relative_to(engine.root)}"
