from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .errors import IngestError

_SKIP_DIRS = {"node_modules", "__pycache__", "__macosx", "backups", "backup", "venv", "cache"}
_SKIP_SUFFIXES = ("-backups", "-backup", ".pretty", ".3dshapes", ".bak")
PROJECT_SUFFIXES = {".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru"}
_LIBRARY_SUFFIXES = {".kicad_sym", ".kicad_mod", ".lib", ".dcm"}
_TABLES = {"sym-lib-table", "fp-lib-table"}
_SHEET_FILE = re.compile(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_TABLE_URI = re.compile(r'\(uri\s+"?\$\{KIPRJMOD\}/([^")]+)"?\)')


@dataclass(frozen=True)
class KicadProject:
    source: Path
    name: str
    schematic: Path | None
    board: Path | None


def is_skipped_dir(name: str) -> bool:
    low = name.lower()
    return low.startswith((".", "_autosave")) or low in _SKIP_DIRS or low.endswith(_SKIP_SUFFIXES)


def is_skipped_file(name: str) -> bool:
    return name.startswith((".", "_autosave-", "~")) or name.endswith((".bak", "-bak"))


def _is_schematic(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.read(200).lstrip().startswith("(kicad_sch")
    except OSError:
        return False


def _sheet_names(schematic: Path) -> list[tuple[str, Path]]:
    """Each sheet file that a schematic names, as written and as a path."""
    try:
        text = schematic.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    names = [raw.replace('\\"', '"').replace("\\\\", "/") for raw in _SHEET_FILE.findall(text)]
    return [(n, Path(os.path.normpath(schematic.parent / n))) for n in dict.fromkeys(names) if n]


def sheet_children(schematic: Path) -> list[Path]:
    found = [
        path for name, path in _sheet_names(schematic)
        if name.endswith(".kicad_sch") and path.is_file() and _is_schematic(path)
    ]  # fmt: skip
    return list(dict.fromkeys(found))


def sheet_tree(schematic: Path) -> list[Path]:
    seen = [schematic]
    for sheet in seen:
        seen += [p for p in sheet_children(sheet) if p not in seen]
    return seen


def _leaves(path: Path, root: Path) -> bool:
    return path.is_symlink() and not path.resolve().is_relative_to(root)


def unread_sheets(schematic: Path) -> list[tuple[str, str]]:
    """Sheet files that are named but cannot be read, each with the file that names it."""
    root = schematic.parent.resolve()
    found = []
    for sheet in sheet_tree(schematic):
        read = {p for p in sheet_children(sheet) if not _leaves(p, root)}
        found += [(name, sheet.name) for name, path in _sheet_names(sheet) if path not in read]
    return found


def root_schematics(folder: Path) -> list[Path]:
    sheets = sorted(p for p in folder.glob("*.kicad_sch") if not is_skipped_file(p.name))
    nested = {child for sheet in sheets for child in sheet_children(sheet) if child != sheet}
    return [p for p in sheets if p not in nested]


def _from_stem(source: Path) -> KicadProject:
    schematic = source.with_suffix(".kicad_sch")
    board = source.with_suffix(".kicad_pcb")
    return KicadProject(
        source=source,
        name=source.stem,
        schematic=schematic if schematic.is_file() else None,
        board=board if board.is_file() else None,
    )


def _from_folder(folder: Path) -> KicadProject | None:
    projects = sorted(p for p in folder.glob("*.kicad_pro") if not is_skipped_file(p.name))
    named = [p for p in projects if p.stem == folder.name]
    choices = named or projects
    if not choices:
        boards = sorted(p for p in folder.glob("*.kicad_pcb") if not is_skipped_file(p.name))
        stems = {p.stem: p for p in [*root_schematics(folder), *boards]}
        choices = list(stems.values())
    if len(choices) > 1:
        names = ", ".join(p.name for p in choices)
        raise IngestError(f"{folder} holds several designs, choose one: {names}")
    return _from_stem(choices[0]) if choices else None


def locate(path: Path) -> KicadProject | None:
    """The project a path belongs to, or None when a folder holds no KiCad design."""
    if path.is_dir():
        return _from_folder(path)
    if path.suffix == ".kicad_sch" and not path.with_suffix(".kicad_pro").is_file():
        # Reading a sub-sheet alone gives wrong references, so use the project above it.
        for project in sorted(path.parent.glob("*.kicad_pro")):
            root = project.with_suffix(".kicad_sch")
            if root.is_file() and path in sheet_tree(root):
                return _from_stem(project)
    return _from_stem(path)


def _table_libraries(table: Path) -> Iterator[Path]:
    """Library files a table names relative to the project, which may sit outside its folder."""
    for uri in _TABLE_URI.findall(table.read_text(encoding="utf-8", errors="replace")):
        library = Path(os.path.normpath(table.parent / uri))
        candidates = library.glob("*.kicad_mod") if library.is_dir() else [library]
        yield from (p for p in candidates if p.suffix in _LIBRARY_SUFFIXES and p.is_file())


def project_files(source: Path) -> list[Path]:
    """Files kicad-cli needs: the design, its sheets wherever they are, rules and local libraries."""
    if source.is_dir():
        return sorted(p for p in source.glob("*.kicad_mod") if not p.is_symlink())
    folder = source.parent
    main = {source} | {p for s in PROJECT_SUFFIXES if (p := source.with_suffix(s)).is_file()}
    extra = set(folder.glob("*.kicad_wks"))
    schematic = source.with_suffix(".kicad_sch")
    if schematic.is_file():
        extra.update(sheet_tree(schematic))
    tables = {folder / name for name in _TABLES if (folder / name).is_file()}
    if tables:
        extra |= tables
        extra.update(library for table in tables for library in _table_libraries(table))
    root = folder.resolve()
    # A link in a downloaded project must not pull in files from elsewhere.
    safe = {p for p in extra if not _leaves(p, root)}
    return sorted(main | safe)
