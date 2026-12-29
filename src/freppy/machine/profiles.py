from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from pydantic import ValidationError

from ..models import Machine

log = logging.getLogger(__name__)

BUILT_IN = Path(__file__).parent / "data"


class UnknownMachineError(ValueError):
    pass


def user_folder() -> Path:
    """Where people put their own profiles: $FREPPY_MACHINES or ~/.config/freppy/machines."""
    return Path(
        os.environ.get("FREPPY_MACHINES") or Path.home() / ".config" / "freppy" / "machines"
    )


def load_profile(path: Path) -> Machine:
    try:
        machine = Machine.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValidationError) as error:
        raise ValueError(f"{path} is not a usable machine profile: {error}") from error
    wrong = [
        name
        for name in ("min_track", "min_gap", "min_drill")
        if not 0 < getattr(machine, name) < 100
    ]
    if machine.max_layers < 1:
        wrong.append("max_layers")
    optional = (
        "min_annular", "min_via_annular", "edge_clearance", "min_hole_gap", "min_text",
        "min_text_width",
    )  # fmt: skip
    wrong += [name for name in optional if (getattr(machine, name) or 0) < 0]
    if machine.max_size and min(machine.max_size) <= 0:
        wrong.append("max_size")
    if machine.tool_diameter is not None and machine.tool_diameter <= 0:
        wrong.append("tool_diameter")
    if wrong:
        raise ValueError(f"{path} has values out of range: {', '.join(wrong)}")
    return machine


def _profiles() -> dict[str, Machine]:
    found: dict[str, Machine] = {}
    for folder in (BUILT_IN, user_folder()):
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                machine = load_profile(path)
            except ValueError as error:
                log.warning("skipped machine profile: %s", error)
                continue
            found[machine.name] = machine
    return found


def list_machines() -> list[Machine]:
    """Built-in profiles and the user's own; a user profile replaces a built-in of the same name."""
    return sorted(_profiles().values(), key=lambda m: m.name)


def get_machine(name: str) -> Machine:
    """A profile by name, or from a path ending in .json."""
    if name.endswith(".json"):
        return load_profile(Path(name).expanduser())
    profiles = _profiles()
    if name not in profiles:
        raise UnknownMachineError(f"unknown machine {name!r}; known: {', '.join(sorted(profiles))}")
    return profiles[name]


def with_layers(machine: Machine, layers: int) -> Machine:
    """The rules of the same maker for this many copper layers. ValueError if it has none."""
    if layers == machine.max_layers:
        return machine
    if layers not in (1, 2, 4):
        raise ValueError(f"{layers} copper layers are not supported; choose 1, 2 or 4")
    if layers == 1:
        two = with_layers(machine, 2) if machine.max_layers > 2 else machine
        # One-layer boards come without plated holes.
        return two.model_copy(update={"max_layers": 1, "plated_holes": False})
    base = re.sub(r"-\d+layer$", "", machine.name)
    profiles = _profiles()
    for name in (f"{base}-{layers}layer", base):
        found = profiles.get(name)
        if found and found.kind == machine.kind and found.max_layers == layers:
            return found
    if machine.max_layers > layers:
        return machine.model_copy(update={"max_layers": layers})
    raise ValueError(f"{machine.name} offers no board with {layers} copper layers")


# KiCad asks for this much where the machine file states no edge limit.
KICAD_EDGE = 0.5


def edge_limit(machine: Machine) -> float:
    """Copper to board edge in mm that search, router, machine check and KiCad all keep."""
    return KICAD_EDGE if machine.edge_clearance is None else machine.edge_clearance
