"""Usage: run.py OUT LIMIT_USD LANES SET:NAME:ARM:ROUND ... Pays for model calls."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from checklist import needed

from freppy.author import Toolkit, build
from freppy.author.ampacity import thin_copper
from freppy.author.saved import SavedPlan
from freppy.engine.drc import export_and_check
from freppy.engine.modules import Modules
from freppy.features.blocks.use import Shelf
from freppy.machine import get_machine
from freppy.models import Severity
from freppy.review import ClaudeCliWorker

MODEL, FAB, MOST = "claude-sonnet-5-5", "jlcpcb-2layer", 0.9
# Above this price for one run a person decides whether to go on.
ASK = 0.40
TEXTS = json.loads(Path(__file__).with_name("descriptions.json").read_text())


async def judged(name: str, found: list, plan: dict | None, folder: Path) -> dict:
    """KiCad and the copper, on the first layout that KiCad accepts. `judge.py` does the rest."""
    machine, toolkit = get_machine(FAB), Toolkit()
    out = {"legal": found[0].legal, "kicad": False, "copper": False}
    for candidate in [c for c in found if c.legal][:20]:
        path = folder / candidate.id / "board.kicad_pcb"
        faults, _ = await asyncio.to_thread(
            export_and_check, Modules(), candidate.design, path, machine
        )
        if any(f.severity == Severity.error for f in faults):
            continue
        amps = needed(name, candidate.design)
        used = SavedPlan.model_validate(plan).plan.model_copy(update={"currents": amps})
        thin = await asyncio.to_thread(thin_copper, used, candidate.design, machine, toolkit)
        out |= {
            "kicad": True, "candidate": candidate.id, "amps": amps,
            "copper": not any(f.severity == Severity.error for f in thin),
            "thin": [f.title for f in thin],
        }  # fmt: skip
        break
    return out


async def one(root: Path, job: str) -> None:
    group, name, arm, _ = job.split(":")
    folder = root / job.replace(":", "-")
    folder.mkdir(parents=True)
    events, plans, began = [], [], time.time()
    found = await build(
        TEXTS[group][name], get_machine(FAB), ClaudeCliWorker(MODEL), candidates=32, jobs=4,
        seed=0, max_cost_usd=MOST, cache=root / "cache", on_event=events.append,
        on_plan=plans.append, blocks=Shelf() if arm == "with" else None,
    )  # fmt: skip
    wall = round(time.time() - began)
    (folder / "events.json").write_text(json.dumps(events))
    (folder / "result.json").write_text(json.dumps([c.model_dump(mode="json") for c in found]))
    (folder / "plan.json").write_text(json.dumps(plans[-1] if plans else None))
    verdict = await judged(name, found, plans[-1] if plans else None, folder)
    usage = events[-1]["usage"]
    used = [b["block"] for b in plans[-1]["plan"].get("blocks", [])] if plans else []
    summary = {
        "job": job, "cost": usage["cost_usd"], "calls": usage["calls"], "wall": wall,
        "blocks": used, "lost": found[0].lost_because, "n_legal": sum(c.legal for c in found),
        "retries": [[e["step"], e["errors"][:3]] for e in events if e["type"] == "retry"],
        **verdict,
    }  # fmt: skip
    (folder / "summary.json").write_text(json.dumps(summary, indent=1))
    if summary["cost"] > ASK:
        (root / "stop").write_text(f"{name} cost ${summary['cost']:.3f}")
    print(f"one of {name} done, ${summary['cost']:.3f}, {wall} s", flush=True)


def spent(root: Path) -> float:
    return sum(json.loads(f.read_text())["cost"] for f in root.glob("*/summary.json"))


async def main(root: Path, limit: float, lanes: int, jobs: list[str]) -> None:
    waiting, running = list(jobs), 0

    async def lane() -> None:
        nonlocal running
        while waiting:
            if (root / "stop").exists():
                print("stopped:", (root / "stop").read_text(), "not run:", waiting, flush=True)
                return
            # What still runs may cost up to its own cap.
            if spent(root) + (running + 1) * MOST > limit:
                print("limit reached, not run:", waiting, flush=True)
                return
            job, running = waiting.pop(0), running + 1
            try:
                if not (root / job.replace(":", "-")).exists():
                    await one(root, job)
            except Exception as e:  # noqa: BLE001
                print(job, "CRASHED", type(e).__name__, e, flush=True)
                waiting.clear()
            finally:
                running -= 1

    await asyncio.gather(*(lane() for _ in range(lanes)))
    print(f"spent ${spent(root):.2f}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3]), sys.argv[4:]))
