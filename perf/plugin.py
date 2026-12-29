from __future__ import annotations

import json
import os
import subprocess
import time

import pytest

from perf.cases import cpu

TESTS: dict[str, dict] = {}
KICAD: dict[str, list[float]] = {}
RAN: list[str] = []


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    RAN.append(item.nodeid)
    used, wall = cpu(), time.perf_counter()
    try:
        return (yield)
    finally:
        entry = TESTS.setdefault(item.nodeid, {"state": "passed"})
        entry["cpu"], entry["wall"] = cpu() - used, time.perf_counter() - wall


def pytest_runtest_logreport(report):
    entry = TESTS.setdefault(report.nodeid, {"state": "passed"})
    if report.outcome != "passed":
        entry["state"] = report.outcome


def pytest_configure():
    """Count kicad-cli calls; each one costs a process start-up."""
    run = subprocess.run

    def counted(args, *rest, **options):
        began = time.perf_counter()
        try:
            return run(args, *rest, **options)
        finally:
            words = [str(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
            if "kicad-cli" in os.path.basename(words[0]):
                name = " ".join(w for w in words[1:4] if not w.startswith("-") and "/" not in w)
                KICAD.setdefault(name, []).append(time.perf_counter() - began)

    subprocess.run = counted


def pytest_sessionfinish():
    """Each pytest-xdist worker writes its own file; the controller ran no tests."""
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    if target := os.environ.get("FREPPY_PERF_OUT"):
        calls = {k: {"calls": len(v), "wall": round(sum(v), 2)} for k, v in KICAD.items()}
        with open(f"{target}/{worker}.json", "w", encoding="utf-8") as f:
            json.dump({"tests": TESTS if RAN else {}, "kicad": calls}, f)
