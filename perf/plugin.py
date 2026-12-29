from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from perf.cases import cpu

TESTS: dict[str, dict] = {}
KICAD: dict[str, list[tuple[float, list[str]]]] = {}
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


def content(args: list[str]) -> str:
    """Identifies a command by its options and the project files, not by their folder."""
    total = hashlib.sha256()
    source = Path(args[-1])
    files = [source] if source.is_file() else []
    if source.is_file():
        files = sorted(p for p in source.parent.iterdir() if p.is_file())[:50]
    folders = {
        str(source.parent),
        str(Path(args[-1]).parents[1]) if len(source.parents) > 1 else "",
    }
    for word in args[1:]:
        if not any(f and word.startswith(f) for f in folders):
            total.update(word.encode() + b"\0")
    for path in files:
        total.update(path.name.encode() + b"\0" + path.read_bytes())
    return total.hexdigest()[:16]


def pytest_configure():
    """Count kicad-cli calls; each one costs a process start-up."""
    run = subprocess.run

    def counted(args, *rest, **options):
        words = [str(a) for a in args] if isinstance(args, (list, tuple)) else [str(args)]
        if "kicad-cli" not in os.path.basename(words[0]):
            return run(args, *rest, **options)
        name = " ".join(w for w in words[1:4] if not w.startswith("-") and "/" not in w)
        key = [content(words), os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0]]
        began = time.perf_counter()
        try:
            return run(args, *rest, **options)
        finally:
            KICAD.setdefault(name, []).append((time.perf_counter() - began, key))

    subprocess.run = counted


def pytest_sessionfinish():
    """Each pytest-xdist worker writes its own file; the controller ran no tests."""
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    if target := os.environ.get("FREPPY_PERF_OUT"):
        calls = {
            k: {
                "calls": len(v),
                "wall": round(sum(t for t, _ in v), 2),
                "keys": [key for _, key in v],
            }
            for k, v in KICAD.items()
        }
        with open(f"{target}/{worker}.json", "w", encoding="utf-8") as f:
            json.dump({"tests": TESTS if RAN else {}, "kicad": calls}, f)
