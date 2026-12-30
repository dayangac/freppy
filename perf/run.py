from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from heapq import heappop, heappush
from pathlib import Path

from perf.cases import CASES

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "perf/results"
BASELINE = REPO / "perf/baseline.json"
BUDGETS = REPO / "perf/budgets.json"
THREADS = {k: "1" for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")}

# A regression must clear all three, so a busy machine alone does not trip it.
RATIO = 1.25
FLOOR_SECONDS = 0.02
SLOWEST = 20
# Tests below this many CPU seconds are left out when the same tests are compared over time.
NOTABLE = 0.05
WORSE = 1.05
HIGHER_IS_BETTER = {"legal", "complete", "score"}
# The command from CONTRIBUTING.md, so the suite budget is about what people wait for.
PARALLEL = ["-n", "4", "--dist", "loadfile"]

STARTUP = {
    "import_freppy": ["-c", "import freppy"],
    "import_models": ["-c", "import freppy.models"],
    "import_cli": ["-c", "import freppy.cli"],
    "cli_help": ["-c", "from freppy.cli import app; app()", "--help"],
    "symbols": ["-c", "from freppy.author.symbols import search_symbols as s; s('LED')"],
    "footprints_cold": ["-c", "from freppy.parts import search_parts as s; s('LED')"],
    "footprints_warm": ["-c", "from freppy.parts import search_parts as s; s('LED')"],
}


def spawn(args: list[str], cwd: Path = REPO, extra: dict | None = None) -> tuple[dict, int, str]:
    """Run a command; CPU time covers every child it waited for."""
    with tempfile.TemporaryFile("w+") as out:
        start = time.perf_counter()
        child = subprocess.Popen(
            args,
            cwd=cwd,
            stdout=out,
            stderr=subprocess.STDOUT,
            env=os.environ | THREADS | (extra or {}),
        )
        _, status, used = os.wait4(child.pid, 0)
        wall = time.perf_counter() - start
        child.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        return {"cpu": used.ru_utime + used.ru_stime, "wall": wall}, child.returncode, out.read()


def pace() -> float:
    """CPU seconds for fixed work, because a loaded machine also makes CPU time slower."""
    times = []
    for _ in range(3):
        start = time.process_time()
        heap: list[tuple[int, int]] = []
        for i in range(40_000):
            heappush(heap, (i * 7919 % 10_007, i))
        while heap:
            heappop(heap)
        times.append(time.process_time() - start)
    return statistics.median(times)


def spread(samples: list[dict]) -> dict:
    out = {"runs": len(samples)}
    for key in ("cpu", "wall"):
        values = [s[key] for s in samples]
        out[key] = {
            "median": round(statistics.median(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
        }
    return out


def failed(output: str) -> dict:
    return {"failed": output.strip()[-600:]}


def run_startup(name: str) -> dict:
    repeats = 9 if name in ("import_freppy", "import_models", "import_cli", "cli_help") else 3
    samples = []
    with tempfile.TemporaryDirectory(prefix="freppy-perf-") as temp:
        for i in range(repeats + 1):
            # Never the user's own cache; a cold start gets a new folder every time.
            cache = Path(temp) / (str(i) if name.endswith("_cold") else "kept")
            sample, code, output = spawn(
                [sys.executable, *STARTUP[name]], extra={"FREPPY_CACHE": str(cache)}
            )
            if code:
                return failed(output)
            if i:
                samples.append(sample)
    return spread(samples)


def run_case(name: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="freppy-perf-") as cache:
        _, code, output = spawn(
            [sys.executable, "-m", "perf.cases", name], extra={"FREPPY_CACHE": cache}
        )
    if code:
        return failed(output)
    found = json.loads(output.strip().splitlines()[-1])
    if "samples" not in found:
        return found
    return spread(found["samples"]) | {"output": found["output"], "quality": found["quality"]}


def folder_of(test: str) -> str:
    return test.split("::")[0].rsplit("/", 1)[0]


def run_tests(repeats: int = 1) -> dict:
    """One run by default, since the suite is long; CPU time for each test limits the noise."""
    samples, runs = [], []
    with tempfile.TemporaryDirectory() as temp:
        for i in range(repeats):
            out = Path(temp) / str(i)
            out.mkdir()
            args = ["-m", "pytest", "-q", *PARALLEL, "-p", "no:cacheprovider", "-p", "perf.plugin"]
            sample, code, output = spawn(
                [sys.executable, *args], extra={"FREPPY_PERF_OUT": str(out)}
            )
            if code not in (0, 1) or not any(out.iterdir()):
                return failed(output)
            samples.append(sample)
            runs.append(merge([json.loads(p.read_text()) for p in sorted(out.iterdir())]))
    return spread(samples) | summarise(runs)


def merge(workers: list[dict]) -> dict:
    out: dict[str, dict] = {"tests": {}, "kicad": {}}
    for part in workers:
        out["tests"] |= part["tests"]
        for name, used in part["kicad"].items():
            total = out["kicad"].setdefault(name, {"calls": 0, "wall": 0.0})
            total["calls"] += used["calls"]
            total["wall"] = round(total["wall"] + used["wall"], 2)
    return out


def summarise(runs: list[dict]) -> dict:
    last = runs[-1]["tests"]
    used = {
        name: statistics.median([r["tests"][name]["cpu"] for r in runs if name in r["tests"]])
        for name in last
    }
    folders: dict[str, dict] = {}
    for name, value in used.items():
        entry = folders.setdefault(folder_of(name), {"tests": 0, "cpu": 0.0})
        entry["tests"] += 1
        entry["cpu"] = round(entry["cpu"] + value, 3)
    slowest = sorted(used, key=used.get, reverse=True)[:SLOWEST]
    return {
        "folders": folders,
        "slowest": [[name, round(used[name], 3)] for name in slowest],
        "kicad": runs[-1]["kicad"],
        "cpu_by_test": {n: round(v, 3) for n, v in sorted(used.items()) if v >= NOTABLE},
        "states": {name: test["state"] for name, test in sorted(last.items())},
    }


def run_gui(repeats: int = 3) -> dict:
    gui = REPO / "gui"
    if not (gui / "node_modules").is_dir() or not any((gui / "src").glob("*.tsx")):
        return {"skipped": "not landed: gui entry point or node_modules"}
    samples = []
    with tempfile.TemporaryDirectory() as temp:
        steps = [
            ["npx", "--no-install", "tsc", "--noEmit"],
            ["npx", "--no-install", "vite", "build", "--outDir", temp, "--emptyOutDir"],
        ]
        for _ in range(repeats):
            total = {"cpu": 0.0, "wall": 0.0}
            for step in steps:
                sample, code, output = spawn(step, gui)
                if code:
                    return failed(output)
                total = {k: total[k] + sample[k] for k in total}
            samples.append(total)
        files = [p for p in Path(temp).rglob("*") if p.is_file()]
        code_files = [p for p in files if p.suffix in (".js", ".css", ".html")]
        sizes = {
            "bundle_bytes": sum(p.stat().st_size for p in files),
            "code_gzip_bytes": sum(len(gzip.compress(p.read_bytes())) for p in code_files),
        }
    return spread(samples) | sizes


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=False)
    return done.stdout.strip()


def tree_digest() -> str:
    """Identifies uncommitted source, which the commit hash alone does not."""
    total = hashlib.sha256()
    for root in ("src", "tests", "gui/src"):
        for path in sorted((REPO / root).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                total.update(str(path.relative_to(REPO)).encode() + b"\0" + path.read_bytes())
    return total.hexdigest()[:16]


def machine() -> dict:
    return {
        "platform": platform.platform(),
        "arch": platform.machine(),
        "cores": os.cpu_count(),
        "python": platform.python_version(),
        "load": [round(v, 1) for v in os.getloadavg()],
    }


def collect(only: list[str], repeat_tests: int = 1) -> dict:
    runners = {
        **{name: lambda n=name: run_startup(n) for name in STARTUP},
        **{name: lambda n=name: run_case(n) for name in CASES},
        "tests": lambda: run_tests(repeat_tests),
        "gui_build": run_gui,
    }
    unknown = set(only) - set(runners)
    if unknown:
        raise SystemExit(f"unknown benchmarks: {', '.join(sorted(unknown))}")
    before = tree_digest()
    result = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "machine": machine(),
        "git": {"commit": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current")},
        "benchmarks": {},
    }
    result["git"]["dirty"] = bool(git("status", "--porcelain"))
    for name in only or runners:
        print(f"{name} ...", file=sys.stderr, flush=True)
        first = pace()
        entry = runners[name]()
        result["benchmarks"][name] = entry | {"pace": round((first + pace()) / 2, 5)}
    result["git"]["tree"] = before
    result["git"]["changed_while_running"] = tree_digest() != before
    return result


def problems(now: dict, base: dict | None, budgets: dict) -> list[str]:
    """Reasons to fail: broken runs, budgets, regressions beyond noise, and lost tests."""
    found = []
    old_all = (base or {}).get("benchmarks", {})
    for name, new in now["benchmarks"].items():
        old = old_all.get(name, {})
        if "failed" in new:
            found.append(f"{name}: did not run")
            continue
        if "skipped" in new:
            if "cpu" in old:
                found.append(f"{name}: ran in the baseline but is skipped now")
            continue
        found += over_budget(name, new, budgets.get(name, {}), budgets.get("pace"))
        found += worse_quality(name, new.get("quality", {}), old.get("quality", {}))
        if name == "tests":
            found += lost_tests(new["states"], old.get("states", {}))
            found += slower_tests(new, old)
        elif "cpu" in old and slower(new["cpu"], old["cpu"], drift(new, old)):
            found.append(
                f"{name}: cpu {old['cpu']['median']:.3f} s became {new['cpu']['median']:.3f} s "
                f"with the machine at {drift(new, old):.2f} times its earlier pace"
            )
    return found


def over_budget(name: str, new: dict, limits: dict, pace: float | None) -> list[str]:
    found = []
    for key, limit in limits.items():
        # The fastest run is the one least disturbed by other work.
        value = new[key]["min"] if isinstance(new[key], dict) else new[key]
        if key == "cpu" and pace and new.get("pace"):
            value /= max(1.0, new["pace"] / pace)
        if value > limit:
            found.append(f"{name}: {key} {value:g} is over the budget of {limit:g}")
    return found


def suspicious(now: dict, before: dict) -> list[str]:
    """A large gain is often a benchmark that hits a new cache or does less work."""
    found = []
    for name, new in now["benchmarks"].items():
        old = before["benchmarks"].get(name, {})
        if "cpu" in new and "cpu" in old and new["cpu"]["median"] * 3 < old["cpu"]["median"]:
            found.append(f"{name} is over 3 times faster: check that it still does the same work")
    return found


def worse_quality(name: str, new: dict, old: dict) -> list[str]:
    """Speed must not be bought with worse boards."""
    found = []
    for key, was in old.items():
        now = new.get(key)
        if now is None:
            found.append(f"{name}: no longer reports {key}")
        elif (now < was / WORSE) if key in HIGHER_IS_BETTER else (now > was * WORSE):
            found.append(f"{name}: {key} went from {was:g} to {now:g}")
    return found


def slower_tests(new: dict, old: dict) -> list[str]:
    """Compare only tests in both results, because a growing suite is not a regression."""
    both = new.get("cpu_by_test", {}).keys() & old.get("cpu_by_test", {}).keys()
    was = sum(old["cpu_by_test"][n] for n in both)
    now = sum(new["cpu_by_test"][n] for n in both) / drift(new, old)
    if was and now > was * RATIO:
        return [
            f"tests: the same {len(both)} tests took {was:.0f} s of cpu and now take {now:.0f} s"
        ]
    return []


def drift(new: dict, old: dict) -> float:
    """How much longer fixed work takes now than it did for the old result.

    Never below 1: `pace` varies more than the benchmarks, so it must not turn a gain into a loss.
    """
    return max(1.0, new["pace"] / old["pace"]) if new.get("pace") and old.get("pace") else 1.0


def slower(new: dict, old: dict, drift: float = 1.0) -> bool:
    new = {k: v / drift for k, v in new.items()}
    return (
        new["median"] > old["median"] * RATIO
        and new["median"] - old["median"] > FLOOR_SECONDS
        and new["min"] > old["max"]
    )


def lost_tests(new: dict[str, str], old: dict[str, str]) -> list[str]:
    found = []
    for title, names in (
        ("failing", [n for n, s in new.items() if s == "failed"]),
        ("gone since the baseline", [n for n in old if n not in new]),
        ("newly skipped", [n for n, s in new.items() if s == "skipped" and old.get(n) == "passed"]),
    ):
        if names:
            found.append(f"tests: {len(names)} {title}, for example {names[0]}")
    return found


def table(now: dict, before: dict | None) -> str:
    rows = [
        f"{'benchmark':<15}{'cpu s':>9}{'min':>9}{'max':>9}{'wall s':>9}{'pace ms':>9}{'change':>9}"
    ]
    for name, new in now["benchmarks"].items():
        if "cpu" not in new:
            state = "skipped" if "skipped" in new else "FAILED"
            rows.append(f"{name:<15} {state}: {new.get('skipped') or new['failed'][-200:]}")
            continue
        old = (before or {}).get("benchmarks", {}).get(name, {})
        change = ""
        if old.get("cpu", {}).get("median"):
            ratio = new["cpu"]["median"] / old["cpu"]["median"] / drift(new, old)
            change = f"{ratio - 1:+.0%}"
        c = new["cpu"]
        rows.append(
            f"{name:<15}{c['median']:>9.3f}{c['min']:>9.3f}{c['max']:>9.3f}"
            f"{new['wall']['median']:>9.3f}{new['pace'] * 1000:>9.1f}{change:>9}"
        )
        if old.get("output") and new.get("output") != old["output"]:
            rows.append(f"{'':<15} output differs from the previous result")
        if new.get("quality"):
            rows.append(" " * 16 + ", ".join(f"{k} {v:g}" for k, v in new["quality"].items()))
        if "code_gzip_bytes" in new:
            rows.append(f"{'':<15} {new['code_gzip_bytes'] / 1024:.0f} KiB of code, gzipped")
        for folder, entry in new.get("folders", {}).items():
            rows.append(f"  {folder:<20} {entry['tests']:>5} tests {entry['cpu']:>8.2f} s cpu")
        for name_, entry in new.get("kicad", {}).items():
            rows.append(
                f"  kicad-cli {name_:<20} {entry['calls']:>4} calls {entry['wall']:>7.2f} s"
            )
        for test, seconds in new.get("slowest", []):
            rows.append(f"  {seconds:>6.2f} s  {test}")
    return "\n".join(rows)


def previous() -> dict:
    """The latest result of each benchmark, since a run may cover only some of them."""
    latest = {}
    for path in sorted(RESULTS.glob("*.json")):
        latest |= {
            name: entry
            for name, entry in json.loads(path.read_text())["benchmarks"].items()
            if "cpu" in entry and "pace" in entry
        }
    return {"benchmarks": latest}


def read(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(prog="perf.run")
    parser.add_argument("only", nargs="*", help="benchmarks to run; default all")
    parser.add_argument("--repeat-tests", type=int, default=1, metavar="N")
    parser.add_argument("--check", action="store_true", help="exit 1 on a problem")
    parser.add_argument("--save-baseline", action="store_true")
    args = parser.parse_args()

    before, base, budgets = previous(), read(BASELINE), read(BUDGETS) or {}
    now = collect(args.only, args.repeat_tests)
    RESULTS.mkdir(parents=True, exist_ok=True)
    target = RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    target.write_text(json.dumps(now, indent=1))
    print(table(now, before))
    if now["git"]["changed_while_running"]:
        print("note: source files changed while this ran")
    found = problems(now, base, budgets)
    for line in found:
        print(f"PROBLEM {line}")
    for line in suspicious(now, base or {"benchmarks": {}}):
        print(f"note: {line}")
    for name, goals in budgets.get("goals", {}).items():
        if "cpu" in now["benchmarks"].get(name, {}):
            for line in over_budget(name, now["benchmarks"][name], goals, None):
                print(f"goal not met (does not fail --check): {line}")
    if args.save_baseline:
        merged = base or {"benchmarks": {}}
        merged = now | {"benchmarks": merged["benchmarks"] | now["benchmarks"]}
        BASELINE.write_text(json.dumps(merged, indent=1))
    return 1 if args.check and found else 0


if __name__ == "__main__":
    raise SystemExit(main())
