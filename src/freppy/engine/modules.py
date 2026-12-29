from __future__ import annotations

import importlib
import inspect
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..interfaces import Worker
from ..models import BuildConfig, RunConfig

KICAD_MAC = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]*")
WORKERS = {"claude-cli": "claude"}

TARGETS = {
    "load": "freppy.ingest",
    "native_checks": "freppy.ingest",
    "apply_edits": "freppy.ingest",
    "find_designs": "freppy.ingest",
    "run_checks": "freppy.checks",
    "route": "freppy.route",
    "unrouted": "freppy.route",
    "get_machine": "freppy.machine",
    "list_machines": "freppy.machine",
    "write_kicad_pcb": "freppy.export",
    "fill_zones": "freppy.export",
    "patch_kicad_pcb": "freppy.export",
    "refill_zones": "freppy.export",
    "patch_kicad_sch": "freppy.export",
    "schematic_steps": "freppy.export",
    "new_erc": "freppy.export",
    "build": "freppy.author",
    "relayout": "freppy.author",
    "with_layers": "freppy.machine",
    "facts_findings": "freppy.review",
    "facts_notes": "freppy.review",
    "gather_facts": "freppy.review",
    "review": "freppy.review",
    "verify": "freppy.review",
    "is_unverified": "freppy.review",
    "propose_fix": "freppy.review",
}


def check_model(name: str) -> None:
    """The name ends up in another program's argument list."""
    if not MODEL_NAME.fullmatch(name):
        raise ValueError("model name has unexpected characters")


def make_worker(config: RunConfig | BuildConfig) -> Worker:
    if config.worker != "claude-cli":
        raise ValueError(f"unknown worker: {config.worker}")
    return importlib.import_module("freppy.review").ClaudeCliWorker(config.model)


def supported(call: Callable[..., Any], **options: Any) -> dict[str, Any]:
    """The options that this version of a module knows."""
    known = inspect.signature(call).parameters
    return {name: value for name, value in options.items() if name in known}


class Modules:
    """Late-bound access to the sibling modules; keyword arguments replace any of them."""

    def __init__(self, **overrides: Callable[..., Any]) -> None:
        unknown = set(overrides) - set(TARGETS) - {"make_worker"}
        if unknown:
            raise TypeError(f"unknown modules: {sorted(unknown)}")
        self._overrides = {"make_worker": make_worker, **overrides}

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._overrides:
            return self._overrides[name]
        if name not in TARGETS:
            raise AttributeError(name)
        return getattr(importlib.import_module(TARGETS[name]), name)

    def workers(self) -> list[str]:
        if self._overrides["make_worker"] is not make_worker:
            return ["fake"]
        return [name for name, exe in WORKERS.items() if shutil.which(exe)]

    def kicad(self) -> bool:
        return bool(shutil.which("kicad-cli")) or KICAD_MAC.exists()
