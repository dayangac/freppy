from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ..ingest import IngestError, kicad_environment
from .kicad import ExportError

_SCRIPT = """
import sys, pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
pcbnew.ZONE_FILLER(board).Fill(board.Zones())
pcbnew.SaveBoard(sys.argv[2], board, True)
"""
_SECONDS = 300


def _python() -> str:
    """The interpreter that ships with KiCad and can import pcbnew."""
    if sys.platform == "darwin":
        root = Path("/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework")
        found = root / "Versions/Current/bin/python3"
    elif sys.platform == "win32":
        base = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "KiCad"
        found = next(iter(sorted(base.glob("*/bin/python.exe"), reverse=True)), base)
    else:
        found = Path(shutil.which("python3", path="/usr/bin") or "/usr/bin/python3")
    if not found.is_file():
        raise ExportError("filling zones needs an installed KiCad")
    return str(found)


def fill_zones(source: Path, target: Path) -> None:
    """Have KiCad fill the zones of `source` and save the result as the new file `target`."""
    source, target = Path(source), Path(target)
    if target.suffix != ".kicad_pcb":
        raise ExportError(f"{target.name} must end in .kicad_pcb")
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"{target} already exists")
    python = _python()
    with tempfile.TemporaryDirectory(prefix="fill-") as tmp:
        board, done = Path(tmp) / "in.kicad_pcb", Path(tmp) / "out.kicad_pcb"
        shutil.copyfile(source, board)
        # Clearance rules live in these files and decide the fill.
        for suffix in (".kicad_pro", ".kicad_dru"):
            if source.with_suffix(suffix).is_file():
                shutil.copyfile(source.with_suffix(suffix), board.with_suffix(suffix))
        try:
            with kicad_environment() as env:
                run = subprocess.run(
                    [python, "-I", "-c", _SCRIPT, str(board), str(done)],
                    cwd=tmp, capture_output=True, text=True, timeout=_SECONDS, check=False, env=env,
                )  # fmt: skip
        except IngestError as e:
            raise ExportError(f"filling zones needs an installed KiCad: {e}") from None
        except subprocess.TimeoutExpired:
            raise ExportError(f"KiCad did not fill the zones within {_SECONDS} s") from None
        if run.returncode or not done.is_file():
            detail = (run.stderr or run.stdout).strip().splitlines()[-1:] or ["no output"]
            raise ExportError(f"KiCad could not fill the zones: {detail[0][:200]}")
        with target.open("xb") as out:
            out.write(done.read_bytes())
