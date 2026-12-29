from __future__ import annotations

import os
from pathlib import Path

from .kicad_files import is_skipped_dir, is_skipped_file, root_schematics, sheet_tree


def is_circuit_json(path: Path) -> bool:
    return path.name == "circuit.json" or path.name.endswith(".circuit.json")


def circuit_name(path: Path) -> str:
    stem = path.name.removesuffix(".json").removesuffix(".circuit")
    return path.parent.name if stem == "circuit" else stem


def _kicad_designs(folder: Path, names: list[str]) -> list[Path]:
    projects = [folder / n for n in names if n.endswith(".kicad_pro")]
    stems = {p.stem for p in projects}
    boards = [folder / n for n in names if n.endswith(".kicad_pcb") and Path(n).stem not in stems]
    stems |= {p.stem for p in boards}
    if projects or not any(n.endswith(".kicad_sch") for n in names):
        return projects + boards
    return boards + [p for p in root_schematics(folder) if p.stem not in stems]


def find_designs(root: Path | str) -> list[dict[str, str]]:
    designs: list[dict[str, str]] = []
    nested: set[str] = set()
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not is_skipped_dir(d))
        folder = Path(current)
        names = sorted(n for n in files if not is_skipped_file(n))
        for path in _kicad_designs(folder, names):
            designs.append({"path": str(path), "name": path.stem, "format": "kicad"})
            schematic = path.with_suffix(".kicad_sch")
            if schematic.is_file():
                nested.update(map(str, sheet_tree(schematic)[1:]))
        designs += [
            {"path": str(p), "name": circuit_name(p), "format": "tscircuit"}
            for p in (folder / n for n in names)
            if is_circuit_json(p)
        ]
    return [d for d in designs if d["path"] not in nested]
