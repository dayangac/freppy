"""`uv run python -m bench.run --arm plain,freppy --cases real:dev --repeats 3 --max-cost 20`"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import arms
from .cases import PRIVATE, ROOT, Case, load_cases, secret, select
from .corpus import build

RESULTS = ROOT / "results"
# A session can overshoot its cap by the call in flight when the cap is reached.
OVERSHOOT = 1.1


class BudgetError(RuntimeError):
    pass


class Ledger:
    """Append-only spend record, so failed and repeated attempts still count."""

    def __init__(self, path: Path, limit: float) -> None:
        self.path, self.limit = path, limit
        self.reserved = 0.0
        self._lock = threading.Lock()
        self.spent = 0.0
        if path.exists():
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.spent = sum(r["cost_usd"] for r in rows)

    def reserve(self, amount: float) -> None:
        with self._lock:
            if self.spent + self.reserved + amount > self.limit + 1e-9:
                raise BudgetError(
                    f"${self.spent:.2f} spent and ${self.reserved:.2f} in flight; "
                    f"${amount:.2f} more could pass ${self.limit:.2f}"
                )
            self.reserved += amount

    def settle(self, reserved: float, cost: float | None, job: str) -> None:
        with self._lock:
            self.reserved -= reserved
            actual = reserved if cost is None else cost
            self.spent += actual
            self.path.parent.mkdir(parents=True, exist_ok=True)
            row = {"job": job, "cost_usd": actual, "known": cost is not None, "at": time.time()}
            with self.path.open("a") as f:
                f.write(json.dumps(row) + "\n")


def _source_digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.py")):
        digest.update(path.relative_to(folder).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()


def config(arm: str, cap: float) -> dict[str, str]:
    """Everything that changes an arm's answers, so results of different setups never mix."""
    out = {"arm": arm}
    if arm == "fake":
        return out
    if arm != "plain":
        out["source"] = _source_digest(ROOT.parent / "src" / "freppy")[:16]
    if arm in arms.MODEL_ARMS:
        out |= {"model": arms.MODEL, "cap": f"{cap:.2f}"}
    if arm == "plain":
        text = arms.PROMPT + json.dumps(arms.SCHEMA) + inspect.getsource(arms.prepare_plain)
        text += inspect.getsource(arms.write_netlist)
        out["prompt"] = hashlib.sha256(text.encode()).hexdigest()[:16]
        out["cli"] = Path(os.path.realpath(arms.CLI)).name
    return out


def config_id(cfg: dict[str, str]) -> str:
    text = json.dumps(cfg, sort_keys=True)
    return f"{cfg['arm']}-{hashlib.sha256(text.encode()).hexdigest()[:8]}"


@dataclass
class Job:
    arm: str
    case: Case
    repeat: int
    folder: Path
    out: Path


def _save(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def execute(job: Job, cap: float, ledger: Ledger, cfg: dict[str, str]) -> str:
    name = f"{job.arm} {job.case.id} #{job.repeat}"
    reserve = cap * OVERSHOOT if job.arm in arms.MODEL_ARMS else 0.0
    ledger.reserve(reserve)
    try:
        outcome = arms.ARMS[job.arm](job.folder, cap, job.repeat)
    except Exception as exc:  # noqa: BLE001
        outcome = arms.Outcome(usable=False, cost_usd=None if reserve else 0.0, error=repr(exc))
    ledger.settle(reserve, outcome.cost_usd, name)
    data = {
        "case": job.case.id,
        "arm": job.arm,
        "repeat": job.repeat,
        "config": cfg,
        "finished": time.time(),
        **outcome.model_dump(mode="json"),
    }
    _save(job.out if outcome.usable else job.out.with_suffix(".failed.json"), data)
    cost = "unknown cost" if outcome.cost_usd is None else f"${outcome.cost_usd:.2f}"
    state = f"{len(outcome.findings)} findings" if outcome.usable else "FAILED"
    note = f" ({outcome.error[:160]})" if outcome.error else ""
    return f"{name}: {state}, {cost}, {outcome.seconds:.0f}s{note}"


def plan(
    names: list[str], cases: list[Case], repeats: int, caps: dict[str, float], runs: Path
) -> tuple[list[Job], dict[str, str]]:
    jobs, ids = [], {}
    folders = {c.id: build(c) for c in cases}
    for repeat in range(1, repeats + 1):
        for case in cases:
            for arm in names:
                if arm == "native" and repeat > 1:
                    continue
                ids[arm] = config_id(config(arm, caps[arm]))
                folder = folders[case.id]
                out = runs / ids[arm] / f"{folder.name}-{repeat}.json"
                if not out.exists():
                    jobs.append(Job(arm, case, repeat, folder, out))
    return jobs, ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.run")
    parser.add_argument("--arm", default="native,plain,freppy")
    parser.add_argument("--cases", default="real:dev")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-cost", type=float, required=True, help="total for this results dir")
    parser.add_argument("--case-cost", type=float, default=1.5, help="cap per case and run")
    parser.add_argument("--low-cost", type=float, default=0.25, help="cap for freppy-low")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--results", type=Path, help="default: bench/results")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    names = args.arm.split(",")
    if unknown := set(names) - arms.ARMS.keys():
        parser.error(f"unknown arm: {', '.join(sorted(unknown))}")
    cases = select(load_cases(), args.cases)
    if any(secret(c) for c in cases):
        args.results = args.results or PRIVATE / "results"
        if args.results.resolve().is_relative_to(ROOT.resolve()):
            parser.error("results of held-out cases must stay outside the repository")
    args.results = args.results or RESULTS
    runs = args.results / "runs"
    caps = dict.fromkeys(names, args.case_cost) | {arms.LOW: args.low_cost}
    jobs, ids = plan(names, cases, args.repeats, caps, runs)
    ledger = Ledger(args.results / "runs" / "spend.jsonl", args.max_cost)
    worst = sum(caps[j.arm] * OVERSHOOT for j in jobs if j.arm in arms.MODEL_ARMS)
    print(
        f"{len(jobs)} runs to do, at most ${worst:.2f}; "
        f"${ledger.spent:.2f} of ${args.max_cost:.2f} already spent"
    )
    if args.dry_run:
        return 0
    current = runs / "current.json"
    known = json.loads(current.read_text()) if current.exists() else {}
    _save(current, known | ids)
    refused = []

    def work(job: Job) -> None:
        if refused:
            return
        try:
            cap = caps[job.arm]
            print(execute(job, cap, ledger, config(job.arm, cap)), flush=True)
        except BudgetError as exc:
            refused.append(str(exc))

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(work, jobs))
    print(f"spent ${ledger.spent:.2f} in total")
    if refused:
        print(f"stopped: {refused[0]}")
    return 2 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
