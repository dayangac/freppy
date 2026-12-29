from __future__ import annotations

from pathlib import Path

from freppy.models import Design, Finding, Part

from .discover import circuit_name, find_designs
from .edits import NEEDS_REFILLING, NEEDS_REROUTING, apply_edits
from .errors import IngestError, KicadCliMissing
from .kicad_board import load_board
from .kicad_cli import kicad_environment, kicad_workspace, run_kicad_cli
from .kicad_files import KicadProject, locate, sheet_tree
from .kicad_schematic import parse_netlist, pin_net_names
from .native import kicad_checks
from .nets import build_nets
from .reconcile import reconcile
from .symbols import read_alternates
from .tscircuit import read_circuit_json, tscircuit_errors

__all__ = [
    "NEEDS_REFILLING",
    "NEEDS_REROUTING",
    "IngestError",
    "KicadCliMissing",
    "apply_edits",
    "find_designs",
    "kicad_environment",
    "load",
    "native_checks",
    "run_kicad_cli",
]

_KICAD_SUFFIXES = {".kicad_pro", ".kicad_sch", ".kicad_pcb"}
_NETLIST_TIMEOUT = 300


def _resolve(path: Path | str) -> Path | KicadProject:
    """A circuit.json path or a KiCad project."""
    path = Path(path).expanduser().absolute()
    if path.is_file():
        if path.suffix == ".json":
            return path
        if path.suffix not in _KICAD_SUFFIXES:
            raise IngestError(f"{path.name} is not a KiCad or circuit.json design")
        project = locate(path)
    elif path.is_dir():
        project = locate(path)
        if project is None:
            designs = find_designs(path)
            if len(designs) == 1:
                return _resolve(designs[0]["path"])
            names = ", ".join(str(Path(d["path"]).relative_to(path)) for d in designs)
            reason = f"holds several designs, choose one: {names}" if names else "holds no design"
            raise IngestError(f"{path} {reason}")
    else:
        raise IngestError(f"{path} does not exist")
    if project is None or not (project.schematic or project.board):
        raise IngestError(f"{path.name} has no schematic or board next to it")
    return project


def _read_schematic(project: KicadProject) -> tuple[list[Part], dict[tuple[str, str], str]]:
    """Parts, and the netlist's net name for each pin."""
    with kicad_workspace(project.source) as workspace:
        command = ["sch", "export", "netlist", "--format", "kicadxml"]
        netlist = workspace.run(command, project.schematic, "netlist.xml", _NETLIST_TIMEOUT)
        alternates = read_alternates(sheet_tree(project.schematic))
        xml = netlist.read_bytes()
        return parse_netlist(xml, alternates), pin_net_names(xml)


def _merge(schematic: list[Part], board: list[Part]) -> list[Part]:
    placed = {part.ref: part for part in board}
    merged = []
    for part in schematic:
        twin = placed.pop(part.ref, None)
        if twin:
            part = part.model_copy(
                update={
                    "placement": twin.placement,
                    "joined": twin.joined,
                    "footprint": part.footprint or twin.footprint,
                    "mpn": part.mpn or twin.mpn,
                    "datasheet": part.datasheet or twin.datasheet,
                }
            )
        merged.append(part)
    return merged + list(placed.values())


def load(path: Path | str) -> Design:
    found = _resolve(path)
    if isinstance(found, Path):
        return read_circuit_json(found, circuit_name(found))
    board, parts, warnings = load_board(found.board) if found.board else (None, [], [])
    if found.schematic:
        try:
            schematic, names = _read_schematic(found)
            if board:
                warnings += reconcile(schematic, names, board, parts)
            parts = _merge(schematic, parts)
        except KicadCliMissing:
            raise
        except IngestError as error:
            if board is None:
                raise
            warnings.insert(
                0,
                f"The schematic could not be read, so parts and nets come from the board: {error}",
            )
    return Design(
        name=found.name,
        format="kicad",
        source=str(found.source),
        parts=parts,
        nets=build_nets(parts),
        board=board,
        warnings=warnings,
    )


def native_checks(path: Path | str) -> list[Finding]:
    found = _resolve(path)
    if isinstance(found, Path):
        return tscircuit_errors(found)
    return kicad_checks(found)
