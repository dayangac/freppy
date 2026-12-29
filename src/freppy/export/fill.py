from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ..ingest import IngestError, kicad_environment
from ..ingest.kicad_cli import app_folder, find_kicad_cli, major
from .patch import put_fill, read_text, write_text
from .sexpr import ExportError, node, nodes
from .source import version
from .spans import Edits, item_id, parse_spans
from .zones import outline

_SCRIPT = """
import sys, pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
pcbnew.ZONE_FILLER(board).Fill(board.Zones())
pcbnew.SaveBoard(sys.argv[2], board, True)
"""
_SECONDS = 300
# KiCad crashes now and then on a board that it fills well the next time.
_TRIES = 3
_WITHOUT_PYTHON = 11
# The newest board format that each KiCad reads.
_FORMATS = {8: 20240108, 9: 20241229, 10: 20260206, 11: 20261031}


def _major() -> int:
    try:
        return major()
    except (IngestError, OSError, ValueError) as e:
        raise ExportError(f"filling zones needs an installed KiCad: {e}") from None


def _python() -> str:
    """The interpreter that ships with KiCad and can import pcbnew."""
    if sys.platform == "darwin":
        found = app_folder() / "Frameworks/Python.framework/Versions/Current/bin/python3"
    elif sys.platform == "win32":
        base = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "KiCad"
        found = next(iter(sorted(base.glob("*/bin/python.exe"), reverse=True)), base)
    else:
        found = Path(shutil.which("python3", path="/usr/bin") or "/usr/bin/python3")
    if not found.is_file():
        raise ExportError("filling zones needs an installed KiCad")
    return str(found)


def _command(done: Path) -> list[str]:
    """What fills the zones of `in.kicad_pcb`, which lies beside `done`, and writes `done`."""
    if _major() < _WITHOUT_PYTHON:
        return [_python(), "-I", "-c", _SCRIPT, str(done.with_stem("in")), str(done)]
    for old in done.parent.glob("in.*"):
        shutil.copyfile(old, done.with_suffix(old.suffix))
    report = str(done.with_suffix(".json"))
    return [str(find_kicad_cli()), "pcb", "drc", "--refill-zones", "--save-board",
            "--format", "json", "--output", report, str(done)]  # fmt: skip


def fill_zones(source: Path, target: Path) -> None:
    """Have KiCad fill the zones of `source` and save the result as the new file `target`."""
    source, target = Path(source), Path(target)
    if target.suffix != ".kicad_pcb":
        raise ExportError(f"{target.name} must end in .kicad_pcb")
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"{target} already exists")
    with tempfile.TemporaryDirectory(prefix="fill-") as tmp:
        board, done = Path(tmp) / "in.kicad_pcb", Path(tmp) / "out.kicad_pcb"
        shutil.copyfile(source, board)
        # Clearance rules live in these files and decide the fill.
        for suffix in (".kicad_pro", ".kicad_dru"):
            if source.with_suffix(suffix).is_file():
                shutil.copyfile(source.with_suffix(suffix), board.with_suffix(suffix))
        try:
            with kicad_environment() as env:
                for _ in range(_TRIES):
                    done.unlink(missing_ok=True)
                    run = subprocess.run(
                        _command(done), cwd=tmp,
                        capture_output=True, text=True, timeout=_SECONDS, check=False, env=env,
                    )  # fmt: skip
                    if run.returncode >= 0:
                        break
        except IngestError as e:
            raise ExportError(f"filling zones needs an installed KiCad: {e}") from None
        except subprocess.TimeoutExpired:
            raise ExportError(f"KiCad did not fill the zones within {_SECONDS} s") from None
        if run.returncode < 0:
            raise ExportError(f"KiCad crashed {_TRIES} times while it filled the zones")
        if run.returncode or not done.is_file():
            lines = [x for x in (run.stderr or run.stdout).splitlines() if x.strip()]
            detail = [x for x in lines if "; substituting " not in x][-1:] or ["no output"]
            raise ExportError(f"KiCad could not fill the zones: {detail[0][:200]}")
        if _major() < _WITHOUT_PYTHON:
            with target.open("xb") as out:
                out.write(done.read_bytes())
            return
        # KiCad 11 saves in a form that older versions cannot open, so only its fill is taken.
        text = read_text(source)
        root = parse_spans(text)
        edits, zones = Edits(text), _pours(root)
        for zone in zones:
            for old in nodes(zone, "filled_polygon"):
                edits.delete((old.start, old.end))
        _take_fills(edits, zones, version(root), read_text(done), source.name)
    write_text(target, edits.apply())


def _pours(root: list) -> list:
    every = [z for f in (*nodes(root, "footprint", "module"), root) for z in nodes(f, "zone")]
    return [z for z in every if node(z, "keepout") is None and node(z, "polygon")]


def _take_fills(edits: Edits, zones: list, saved_as: int, made: str, name: str) -> None:
    found = _by_place(parse_spans(made))
    for zone in zones:
        twins = found.get(item_id(zone)) or found.get(_place(zone)) or []
        if len(twins) == 1:
            fills = [made[x.start : x.end] for x in nodes(twins[0], "filled_polygon")]
        elif not twins and "teardrop" in str(node(zone, "attr")):
            # KiCad 11 draws teardrops anew; their copper is their outline.
            fills = [_whole(zone)]
        else:
            raise ExportError(f"KiCad's fill does not match the zones of {name}")
        put_fill(edits, zone, saved_as, fills)


def refill_zones(source: Path, target: Path) -> None:
    """Save `source` as the new file `target` with KiCad's fill in every zone that has none.

    Unlike `fill_zones`, all other text of the board stays as it is.
    """
    source, target = Path(source), Path(target)
    text = read_text(source)
    root = parse_spans(text)
    empty = [z for z in _pours(root) if node(z, "filled_polygon") is None]
    if empty:
        if version(root) > _FORMATS.get(_major(), max(_FORMATS.values())):
            raise ExportError(
                f"{source.name} was saved by a newer KiCad than the installed {_major()}, "
                "and its zones can only be filled there"
            )
        with tempfile.TemporaryDirectory(prefix="refill-") as tmp:
            done = Path(tmp) / "filled.kicad_pcb"
            fill_zones(source, done)
            made = read_text(done)
        edits = Edits(text)
        _take_fills(edits, empty, version(root), made, source.name)
        text = edits.apply()
    if target.suffix != ".kicad_pcb":
        raise ExportError(f"{target.name} must end in .kicad_pcb")
    write_text(target, text)


def _whole(zone: list) -> str:
    points = " ".join(f"(xy {x:.6f} {y:.6f})" for x, y in outline(zone))
    return f'(filled_polygon (layer "{node(zone, "layer")[1]}") (pts {points}))'


def _place(zone: list) -> tuple:
    layers = sorted(str(v) for x in nodes(zone, "layer", "layers") for v in x[1:])
    corners = [(round(x, 4), round(y, 4)) for x, y in outline(zone)]
    return tuple(layers), str((node(zone, "net_name") or [""])[-1]), tuple(corners)


def _by_place(root: list) -> dict:
    found: dict = {}
    for owner in (*nodes(root, "footprint"), root):
        for zone in nodes(owner, "zone"):
            for key in {item_id(zone), _place(zone)} - {None}:
                found.setdefault(key, []).append(zone)
    return found
