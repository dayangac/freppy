from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..ingest.kicad_files import project_files
from ..models import Design, Finding, Machine
from .findings import normalise
from .modules import Modules


def _has_rules(project: Path) -> bool:
    """Whether a project file holds limits of its own; KiCad fills in defaults for the rest."""
    try:
        found = json.loads(project.read_bytes())
        rules = found.get("board", {}).get("design_settings", {}).get("rules")
        return bool(rules or found.get("net_settings", {}).get("classes"))
    except (OSError, ValueError, AttributeError):
        return False


def _project_rules(project: Path) -> list[Path]:
    found = [project.with_suffix(s) for s in (".kicad_pro", ".kicad_dru")]
    return [p for p in found if p.is_file() and (p.suffix == ".kicad_dru" or _has_rules(p))]


def _copy_libraries(project: Path, folder: Path) -> None:
    """Copy the footprint table and the libraries it names, as far as they lie in the project."""
    root = project.parent.resolve()
    for source in project_files(project):
        if source.name != "fp-lib-table" and source.suffix != ".kicad_mod":
            continue
        if source.resolve().is_relative_to(root) and source.is_relative_to(project.parent):
            target = folder / source.relative_to(project.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def export(
    modules: Modules,
    design: Design,
    path: Path,
    machine: Machine,
    project: Path | None = None,
    original: Design | None = None,
) -> list[str]:
    """Export a design into a new or empty folder and fill its zones. Returns the exporter's notes.

    With `original`, the design as it was loaded, only the differences are patched into a copy of
    its board file. Without it the whole board is written anew.

    The settings of `project`, a KiCad file, outrank the machine, and its libraries are put
    beside the board.
    """
    folder = path.parent
    if folder.exists() and any(folder.iterdir()):
        raise FileExistsError(f"{folder.resolve()} already holds files; export needs a new folder")
    folder.mkdir(parents=True, exist_ok=True)
    raw = path.with_name("unfilled.kicad_pcb") if original or design.board.zones else path
    rules = _project_rules(project) if project else []
    if project:
        _copy_libraries(project, path.parent)
    own = any(p.suffix == ".kicad_pro" for p in rules)
    limits = None if own else machine
    if original:
        notes = modules.patch_kicad_pcb(design, raw, original=original, machine=limits)
    else:
        notes = modules.write_kicad_pcb(design, raw, limits)
    # The rules decide the fill, so they must be in place before it.
    for source in rules:
        shutil.copyfile(source, raw.with_suffix(source.suffix))
    if raw != path:
        (modules.refill_zones if original else modules.fill_zones)(raw, path)
        for suffix in (".kicad_pro", ".kicad_dru"):
            if raw.with_suffix(suffix).exists():
                raw.with_suffix(suffix).rename(path.with_suffix(suffix))
        raw.unlink()
    return list(notes or [])


def export_and_check(
    modules: Modules,
    design: Design,
    path: Path,
    machine: Machine,
    project: Path | None = None,
    original: Design | None = None,
) -> tuple[list[Finding], list[str]]:
    """Export as above and run KiCad DRC on the file. Returns the findings and the notes."""
    notes = export(modules, design, path, machine, project, original)
    return normalise(modules.native_checks(path), "native"), notes
