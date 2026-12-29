from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
import os
import random
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from ..models import Candidate, Machine
from .errors import AuthorStop, finding
from .evaluate import Job, errors_in, evaluate, fitness
from .plan import Plan, box, part_area
from .schemas import Idea
from .toolkit import Toolkit, Variant

BATCH = 8
ELITE = 4
FIRST_TRY = 3
PATIENCE = 3
STUCK = 8
LEVEL = 0.1

_state: tuple = ()


def _start(plan: str, ideas: list[str], machine: str, toolkit: Toolkit) -> None:
    global _state
    _state = (
        Plan.model_validate_json(plan),
        [Idea.model_validate_json(i) for i in ideas],
        Machine.model_validate_json(machine),
        toolkit,
    )


def _work(job: Job) -> Candidate:
    return evaluate(*_state, job)


async def check_workers() -> None:
    """Start one worker process, so that a script that cannot is told before anything is paid."""
    pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
    try:
        await asyncio.get_running_loop().run_in_executor(pool, os.getpid)
    except BrokenProcessPool as e:
        raise AuthorStop(
            "author.workers", "Layout workers cannot start",
            "Most likely the script that calls build has no `if __name__ == \"__main__\":` guard, so "
            f"each worker runs the script again. Its own error is on stderr. {e}",
        ) from None  # fmt: skip
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


class Pool:
    """Runs jobs in processes, or in one thread when `jobs` is 0."""

    def __init__(self, plan: Plan, ideas: list[Idea], machine: Machine, toolkit: Toolkit, jobs):
        self._args = (plan, ideas, machine, toolkit)
        self._jobs = jobs
        self._pool: ProcessPoolExecutor | None = None
        self._returned = False

    def _open(self) -> ProcessPoolExecutor:
        plan, ideas, machine, toolkit = self._args
        return ProcessPoolExecutor(
            self._jobs,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_start,
            initargs=(
                plan.model_dump_json(),
                [i.model_dump_json() for i in ideas],
                machine.model_dump_json(),
                toolkit,
            ),
        )

    async def run(self, job: Job) -> Candidate:
        if not self._jobs:
            return await asyncio.to_thread(evaluate, *self._args, job)
        if self._pool is None:
            self._pool = self._open()
        pool = self._pool
        try:
            done = await asyncio.get_running_loop().run_in_executor(pool, _work, job)
            self._returned = True
            return done
        except BrokenProcessPool as e:
            if not self._returned:
                raise AuthorStop(
                    "author.workers", "The layout workers died before any layout came back",
                    "They had started, so the likely cause is too little memory or a crash in the "
                    f"solver or router. {e}",
                ) from None  # fmt: skip
            if self._pool is pool:
                self._pool = None
            lost = finding("author.crash", "The worker process for this candidate died", str(e))
            return Candidate(id=job.id, parent=job.parent, findings=[lost])

    def close(self) -> None:
        if self._pool is None:
            return
        running = list((self._pool._processes or {}).values())
        self._pool.shutdown(wait=False, cancel_futures=True)
        for process in running:
            with contextlib.suppress(OSError, ValueError):
                process.terminate()
        self._pool = None


def default_jobs() -> int:
    return max(1, min(8, (os.cpu_count() or 2) - 2))


def first_size(plan: Plan, idea: Idea) -> tuple[float, float]:
    """The given board size, the idea's own, or one with room for routing."""
    if plan.size_fixed:
        return plan.width, plan.height
    boxes = [box(p) for p in plan.parts]
    longest = max(max(x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes)
    area = part_area(plan)
    if plan.size_limit:
        # Start with room to route; the search shrinks from there.
        share = min(1.0, max(0.5, (4 * area / (plan.width * plan.height)) ** 0.5))
        return round(plan.width * share, 1), round(plan.height * share, 1)
    # The board is trimmed to what is on it, so the start only has to be possible to place.
    most, edge = 2.2 * area, 2 * plan.outline.margin
    width, height = idea.width, idea.height
    if width * height < 1.3 * area or max(width, height) < longest + 2:
        width = max(longest + 1, (1.4 * most) ** 0.5)
        height = max(most / width, 6)
    shrink = min(1.0, (most / (width * height)) ** 0.5)
    if max(width, height) * shrink >= longest + 1:
        width, height = width * shrink, height * shrink
    return round(width + edge, 1), round(height + edge, 1)


class Search:
    """A small evolutionary loop. Equal seeds and settings give equal results."""

    def __init__(self, plan: Plan, ideas: list[Idea], machine: Machine, seed: int, prefix="c"):
        self.plan, self.ideas, self.machine = plan, ideas, machine
        self.rng = random.Random(f"freppy/{seed}")
        self.prefix = prefix
        self.made = 0
        self.jobs: dict[str, Job] = {}
        self.results: dict[str, Candidate] = {}
        self._keys: set[str] = set()

    def base(self, idea: int) -> Variant:
        width, height = first_size(self.plan, self.ideas[idea])
        return Variant(idea=idea, seed=self.rng.randrange(2**31), width=width, height=height)

    def _job(self, variant: Variant, parent: str | None, generation: int) -> Job:
        key = variant.model_dump_json()
        if key in self._keys:
            variant = variant.model_copy(update={"seed": self.rng.randrange(2**31)})
            key = variant.model_dump_json()
        self._keys.add(key)
        job = Job(
            id=f"{self.prefix}{self.made:04d}", parent=parent, generation=generation,
            variant=variant,
        )  # fmt: skip
        self.made += 1
        self.jobs[job.id] = job
        return job

    def ranked(self) -> list[Candidate]:
        """Best first; ties break on the id, so the order never depends on timing."""
        return sorted(
            self.results.values(), key=lambda c: (*(-v for v in fitness(c)), c.id)
        )

    def batch(self, size: int, generation: int) -> list[Job]:
        rng = self.rng
        if not self.results:
            jobs = [self._job(self.base(i), None, 0) for i in range(min(size, len(self.ideas)))]
            while len(jobs) < size:
                start = jobs[rng.randrange(min(len(jobs), len(self.ideas)))]
                jobs.append(self._job(self.mutate(start.variant), start.id, 0))
            return jobs
        parents = self.ranked()[:ELITE]
        jobs = []
        for _ in range(size):
            one = min(rng.choices(range(len(parents)), k=2))
            variant = self.jobs[parents[one].id].variant
            if len(parents) > 1 and rng.random() < 0.25:
                variant = self.cross(variant, self.jobs[rng.choice(parents).id].variant)
            struggling = not parents[one].legal
            jobs.append(
                self._job(self.mutate(variant, struggling), parents[one].id, generation)
            )
        return jobs

    def cross(self, a: Variant, b: Variant) -> Variant:
        pick = {
            name: getattr(self.rng.choice((a, b)), name)
            for name in ("slack", "spacing", "rotations", "bottom")
        }
        size = self.rng.choice((a, b))
        return a.model_copy(update={**pick, "width": size.width, "height": size.height})

    def mutate(self, variant: Variant, struggling: bool = False) -> Variant:
        rng = self.rng
        change: dict = {"seed": rng.randrange(2**31)}
        options = ["slack", "spacing", "rotation", "idea"]
        if not self.plan.size_fixed:
            options += ["size", "size"]
        flippable = [
            p.ref for p in self.plan.parts
            if len(p.numbers) == 2 and not any(d.drill for d in p.shape.pads)
        ]  # fmt: skip
        if self.machine.max_layers > 1 and self.machine.plated_holes and flippable:
            options.append("side")
        for kind in rng.sample(options, rng.choice((0, 1, 1, 2))):
            if kind == "slack":
                low, high = (1.2, 2.5) if struggling else (0.6, 1.8)
                change["slack"] = round(rng.uniform(low, high), 2)
            elif kind == "spacing":
                change["spacing"] = rng.choice((0.1, 0.25, 0.4, 0.6, 0.9))
            elif kind == "rotation":
                turns = dict(variant.rotations)
                ref = rng.choice(self.plan.parts).ref
                if ref in turns and rng.random() < 0.5:
                    del turns[ref]
                else:
                    turns[ref] = rng.choice((0.0, 90.0, 180.0, 270.0))
                change["rotations"] = turns
            elif kind == "idea" and len(self.ideas) > 1:
                change["idea"] = rng.randrange(len(self.ideas))
            elif kind == "side":
                change["bottom"] = sorted(set(variant.bottom) ^ {rng.choice(flippable)})
            elif kind == "size":
                grow = rng.uniform(1.05, 1.35) if struggling else rng.uniform(0.75, 1.12)
                shape = rng.uniform(0.85, 1.18)
                wide = max(5, variant.width * grow**0.5 * shape)
                high = max(5, variant.height * grow**0.5 / shape)
                if self.plan.size_limit:
                    wide, high = min(wide, self.plan.width), min(high, self.plan.height)
                change["width"], change["height"] = round(wide, 1), round(high, 1)
        return variant.model_copy(update=change)


async def explore(
    search: Search,
    pool: Pool,
    count: int,
    emit: Callable[..., None],
    *,
    first_legal: bool = False,
    stop: Callable[[], bool] = lambda: False,
    share: Callable[[Candidate], None] = lambda _: None,
) -> str:
    """Fill `search.results` with up to `count` more candidates. Returns why it stopped."""
    flat, generation, left = 0, 0, count
    patience = max(PATIENCE, count // BATCH // 4)
    closest: tuple[float, ...] = ()
    best: Candidate | None = next((c for c in search.ranked() if c.legal), None)
    while left > 0:
        if stop():
            return "stopped"
        jobs = search.batch(min(left, FIRST_TRY if first_legal else BATCH), generation)
        left -= len(jobs)
        before = best.score if best else None
        tasks = [asyncio.create_task(pool.run(j)) for j in jobs]
        try:
            for next_done in asyncio.as_completed(tasks):
                done = await next_done
                search.results[done.id] = done
                better = done.legal and (best is None or fitness(done) > fitness(best))
                best = done if better else best
                share(done)
                emit("candidate", **summary(done, search.jobs[done.id], better))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        ranked = search.ranked()
        best = ranked[0] if ranked[0].legal else None
        emit(
            "generation",
            generation=generation,
            tried=len(search.results),
            left=left,
            legal=sum(c.legal for c in ranked),
            best=best.id if best else None,
            score=best.score if best else None,
        )
        generation += 1
        if best and first_legal:
            return "legal"
        if best:
            flat = 0 if before is None or best.score > before + LEVEL else flat + 1
            if flat >= patience:
                return "levelled"
            continue
        if all(_crashed(c) for c in ranked):
            return "crashed"
        flat = 0 if fitness(ranked[0]) > closest else flat + 1
        closest = fitness(ranked[0])
        if flat >= STUCK:
            return "stuck"
    return "count"


def _crashed(candidate: Candidate) -> bool:
    return any(f.rule == "author.crash" for f in candidate.findings)


def summary(candidate: Candidate, job: Job, best: bool) -> dict:
    return {
        "id": candidate.id,
        "parent": candidate.parent,
        "generation": job.generation,
        "note": candidate.note,
        "step": candidate.step,
        "variant": job.variant.model_dump(),
        "legal": candidate.legal,
        "score": candidate.score,
        "metrics": candidate.metrics,
        "lost_because": candidate.lost_because,
        "errors": [f.title for f in errors_in(candidate.findings)][:5],
        "leads": best,
    }
