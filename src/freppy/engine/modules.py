from __future__ import annotations

import dataclasses
import functools
import importlib
import inspect
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..interfaces import Worker
from ..models import BuildConfig, ChatConfig, Design, Finding, Machine, RunConfig
from ..system import find_program

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]*")
WORKERS = {"claude-cli": "claude", "codex-cli": "codex"}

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


Config = RunConfig | BuildConfig | ChatConfig


def make_worker(config: Config, rules: Any = None) -> Worker:
    return importlib.import_module("freppy.features.workers.choose").worker_for(config, rules)


def supported(call: Callable[..., Any], **options: Any) -> dict[str, Any]:
    """The options that this version of a module knows."""
    known = inspect.signature(call).parameters
    return {name: value for name, value in options.items() if name in known}


class Modules:
    """Late-bound access to the sibling modules; keyword arguments replace any of them.

    Once bound to a workspace, the limits of its project file hold in all of them.
    """

    def __init__(self, **overrides: Callable[..., Any]) -> None:
        unknown = set(overrides) - set(TARGETS) - {"make_worker"}
        if unknown:
            raise TypeError(f"unknown modules: {sorted(unknown)}")
        self._overrides = {"make_worker": make_worker, **overrides}
        self._root: Path | None = None

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._overrides and name not in TARGETS:
            raise AttributeError(name)
        found = self._overrides.get(name) or getattr(importlib.import_module(TARGETS[name]), name)
        if name in ("build", "relayout") and (rules := self.rules()):
            return _with_limits(found, rules)
        return found

    def bind(self, root: Path) -> None:
        self._root = Path(root)

    def rules(self) -> Any:
        """What the project file asks for, or None. Raises ValueError if it cannot be read."""
        if self._root is None:
            return None
        return importlib.import_module("freppy.features.workers.rules").read_rules(self._root)

    def settle[C: Config](self, config: C) -> C:
        """The config with the user's own defaults in place of what the caller left out."""
        choose = importlib.import_module("freppy.features.workers.choose")
        return choose.settled(config, self.rules(), self.get_machine)

    def make_worker(self, config: Config) -> Worker:
        make = self._overrides["make_worker"]
        return make(config, self.rules()) if make is make_worker else make(config)

    def get_machine(self, name: str) -> Machine:
        machine, rules = self.__getattr__("get_machine")(name), self.rules()
        return _rules_module().narrowed(machine, rules) if rules else machine

    def with_layers(self, machine: Machine, layers: int) -> Machine:
        inner, rules = self.__getattr__("with_layers"), self.rules()
        return (_rules_module().Layered(rules, inner) if rules else inner)(machine, layers)

    def run_checks(self, design: Design, facts: Any) -> list[Finding]:
        found, rules = self.__getattr__("run_checks")(design, facts), self.rules()
        if not rules:
            return found
        house = importlib.import_module("freppy.features.workers.house")
        return [*found, *house.house_findings(design, rules)]

    def workers(self) -> list[str]:
        if self._overrides["make_worker"] is not make_worker:
            return ["fake"]
        return [name for name, exe in WORKERS.items() if find_program(exe)]

    def kicad(self) -> bool:
        from ..ingest.kicad_cli import KicadCliMissing, find_kicad_cli

        try:
            return bool(find_kicad_cli())
        except KicadCliMissing:
            return False


def _with_limits(author: Callable[..., Any], rules: Any) -> Callable[..., Any]:
    """An author whose every candidate is also judged by the limits of the project."""
    if not supported(author, toolkit=None):
        return author
    kit = importlib.import_module("freppy.author").Toolkit()
    house = importlib.import_module("freppy.features.workers.house")
    toolkit = dataclasses.replace(
        kit,
        machine_check=house.HouseCheck(rules, kit.machine_check),
        with_layers=_rules_module().Layered(rules, kit.with_layers),
    )
    return functools.partial(author, toolkit=toolkit)


def _rules_module() -> Any:
    return importlib.import_module("freppy.features.workers.rules")
