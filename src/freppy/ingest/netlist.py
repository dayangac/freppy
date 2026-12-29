from __future__ import annotations

import hashlib
import os
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from freppy.models import Board, Part

from .kicad_board import load_board
from .kicad_cli import find_kicad_cli, kicad_version, kicad_workspace
from .kicad_files import KicadProject, project_files, sheet_tree
from .kicad_schematic import flagged, parse_netlist, pin_net_names
from .reconcile import Comparison, compare
from .symbols import read_alternates

_TIMEOUT = 300
_KEPT_RESULTS = 16

_kept: OrderedDict[str, Future[Any]] = OrderedDict()
_lock = Lock()


@dataclass(frozen=True)
class Netlist:
    parts: list[Part]
    # The netlist's own name for each pin, "unconnected-(...)" included.
    names: dict[tuple[str, str], str]
    off_board: frozenset[str] = frozenset()
    off_bom: frozenset[str] = frozenset()


def forget() -> None:
    with _lock:
        _kept.clear()


def _once(key: str, make: Callable[[], Any]) -> Any:
    """The result for these contents; callers that arrive meanwhile wait for the first one."""
    with _lock:
        if known := _kept.get(key):
            _kept.move_to_end(key)
        else:
            mine = _kept[key] = Future()
            while len(_kept) > _KEPT_RESULTS:
                _kept.popitem(last=False)
    if known:
        return known.result()
    try:
        mine.set_result(make())
    except BaseException as error:
        with _lock:
            if _kept.get(key) is mine:
                del _kept[key]
        mine.set_exception(error)
        raise
    return mine.result()


def _digest(kind: str, folder: Path, files: Iterable[Path]) -> str:
    cli = find_kicad_cli()
    found = hashlib.sha256(f"{kind}\0{cli}\0{kicad_version(cli)}\0".encode())
    for path in files:
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        found.update(f"{os.path.relpath(path, folder)}\0{content}\0".encode())
    return found.hexdigest()


def _export(project: KicadProject) -> Netlist:
    with kicad_workspace(project.source) as workspace:
        command = ["sch", "export", "netlist", "--format", "kicadxml"]
        xml = workspace.run(command, project.schematic, "netlist.xml", _TIMEOUT).read_bytes()
    alternates = read_alternates(sheet_tree(project.schematic))
    return Netlist(
        parse_netlist(xml, alternates),
        pin_net_names(xml),
        flagged(xml, "exclude_from_board"),
        flagged(xml, "exclude_from_bom"),
    )


def read_netlist(project: KicadProject) -> Netlist:
    """Shared between calls, so callers must copy the parts before changing them."""
    files = [p for p in project_files(project.source) if p.suffix != ".kicad_pcb"]
    key = _digest("netlist", project.source.parent, files)
    return _once(key, lambda: _export(project))


def compare_board(project: KicadProject, board: Board | None = None) -> Comparison:
    """How the board's nets relate to the schematic's; `board` is its unchanged content if read."""

    def make() -> Comparison:
        netlist = read_netlist(project)
        return compare(netlist.parts, netlist.names, board or load_board(project.board)[0])

    return _once(_digest("board", project.source.parent, project_files(project.source)), make)
