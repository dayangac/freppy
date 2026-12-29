from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

from ...ingest import IngestError, kicad_environment
from ...ingest.kicad_cli import find_kicad_cli, major
from ...ingest.sexpr import parse
from .errors import ConvertError
from .lands import Hole, Land, region, sides_of

JUDGE = "KiCad"
SECONDS = 120
# File types that KiCad reads and freppy does not.
_PADS = """
import json, sys, pcbnew
plug = pcbnew.PCB_IO_MGR.PluginFind(pcbnew.PCB_IO_MGR.KICAD_SEXP)
MM = 1e6
def loops(poly):
    out = []
    for i in range(poly.OutlineCount()):
        rings = [poly.Outline(i)] + [poly.Hole(i, k) for k in range(poly.HoleCount(i))]
        out.append([[[r.CPoint(n).x / MM, r.CPoint(n).y / MM] for n in range(r.PointCount())]
                    for r in rings])
    return out
with open(sys.argv[2], "w") as out:
    for folder, name in json.load(open(sys.argv[1])):
        try:
            pads = []
            for p in plug.FootprintLoad(folder, name, False).Pads():
                layers = [pcbnew.LayerName(n) for n in p.GetLayerSet().Seq()]
                copper = list(p.GetLayerSet().CuStack())
                poly = pcbnew.SHAPE_POLY_SET()
                first = copper[0] if copper else pcbnew.F_Cu
                p.TransformShapeToPolygon(poly, first, 0, 500, pcbnew.ERROR_INSIDE)
                poly.Simplify()
                d, at = p.GetDrillSize(), p.GetPosition()
                bare = (p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH
                        and p.GetShape(first) != pcbnew.PAD_SHAPE_CUSTOM
                        and max(p.GetSize(first)) <= max(d) + 1)
                pads.append({
                    "number": p.GetNumber(), "loops": loops(poly), "layers": layers,
                    "copper": [n for n in layers if n.endswith(".Cu")], "bare": bool(bare),
                    "drill": [d.x / MM, d.y / MM], "at": [at.x / MM, at.y / MM],
                    "angle": p.GetOrientationDegrees(),
                    "oval": p.GetDrillShape() == pcbnew.PAD_DRILL_SHAPE_OBLONG,
                    "plated": p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH,
                })
            row = {"pads": pads}
        except Exception as e:
            row = {"error": str(e)[:200]}
        out.write(json.dumps(row) + "\\n")
"""

_IMPORT = """
import json, os, sys, pcbnew
m = pcbnew.PCB_IO_MGR
source, kind, target = sys.argv[1:4]
plug, kicad = m.PluginFind(getattr(m, kind)), m.PluginFind(m.KICAD_SEXP)
names = [str(n) for n in plug.FootprintEnumerate(source)]
os.makedirs(target)
done = []
for i, name in enumerate(names[:2000]):
    try:
        part = plug.FootprintLoad(source, name, False)
        part.SetFPID(pcbnew.LIB_ID("", "p%d" % i))
        kicad.FootprintSave(target, part)
        done.append(["p%d" % i, name])
    except Exception as e:
        sys.stderr.write(repr(e)[:200] + "\\n")
print("\\n" + json.dumps(done))
"""


def _run(script: str, *args: str, seconds: float = SECONDS) -> str:
    from ...export.fill import _WITHOUT_PYTHON, _major, _python
    from ...export.sexpr import ExportError

    try:
        if _major() >= _WITHOUT_PYTHON:
            raise ConvertError(
                f"KiCad {_major()} has no Python any more, so it cannot measure the pads; "
                "KiCad 9 or 10 can"
            )
        python = _python()
        with kicad_environment() as env:
            run = subprocess.run(
                [python, "-I", "-c", script, *args],
                capture_output=True, text=True, timeout=seconds, check=False, env=env,
            )  # fmt: skip
    except (ExportError, IngestError):
        raise ConvertError("KiCad is not installed") from None
    except subprocess.TimeoutExpired:
        raise ConvertError(f"KiCad gave no answer within {seconds:.0f} s") from None
    if run.returncode:
        raise ConvertError("KiCad could not read the file")
    return run.stdout


def _land(row: dict) -> Land:
    drill, layers = row["drill"], row["layers"]
    hole = None
    if drill[0] > 0:
        size = drill if row["oval"] else [drill[0], drill[0]]
        hole = Hole(*row["at"], *size, row["angle"] % 360)
    copper = not row["bare"]
    sides = sides_of(row["copper"]) if copper else frozenset()
    # KiCad lists all 32 layers for a pad that goes through the board.
    if {"F", "B"} <= sides:
        sides = frozenset("FB")
    return Land(
        number=row["number"],
        regions=tuple(region(r) for r in row["loops"]) if copper else (),
        sides=sides,
        hole=hole,
        plated=row["plated"],
        openings=frozenset(n for n in layers if n.endswith((".Mask", ".Paste"))),
    )


def read_footprints(
    jobs: Iterable[tuple[Path, str]], seconds: float = SECONDS
) -> list[list[Land] | str]:
    """The pads of footprints in `.pretty` folders as KiCad sees them, or why it cannot."""
    with tempfile.TemporaryDirectory(prefix="judge-") as tmp:
        wanted, found = Path(tmp) / "jobs.json", Path(tmp) / "pads.jsonl"
        wanted.write_text(json.dumps([(str(folder), name) for folder, name in jobs]))
        _run(_PADS, str(wanted), str(found), seconds=seconds)
        rows = [json.loads(line) for line in found.read_text().splitlines()]
    return [r["error"] if "error" in r else [_land(p) for p in r["pads"]] for r in rows]


def judge_text(text: str) -> list[Land]:
    with tempfile.TemporaryDirectory(prefix="judge-") as tmp:
        folder = Path(tmp) / "part.pretty"
        folder.mkdir()
        (folder / "part.kicad_mod").write_text(text, encoding="utf-8")
        found = read_footprints([(folder, "part")])
    if not found or isinstance(found[0], str):
        raise ConvertError(f"KiCad could not read the file: {found[0] if found else ''}")
    return found[0]


def _import_by_command(source: Path, target: Path) -> list[tuple[Path, str]] | None:
    """The same as `_IMPORT` with a KiCad that has no Python, or None for one that has."""
    from ...export.fill import _WITHOUT_PYTHON

    try:
        if major() < _WITHOUT_PYTHON:
            return None
        with kicad_environment() as env:
            subprocess.run(
                [str(find_kicad_cli()), "fp", "upgrade", "--output", str(target), str(source)],
                capture_output=True, text=True, timeout=SECONDS, check=False, env=env,
            )  # fmt: skip
    except (IngestError, OSError, ValueError):
        raise ConvertError("KiCad is not installed") from None
    except subprocess.TimeoutExpired:
        raise ConvertError(f"KiCad gave no answer within {SECONDS} s") from None
    files = sorted(target.glob("*.kicad_mod"))[:2000]
    if not files:
        raise ConvertError("KiCad found no footprints in the file")
    return [(f, str(parse(f.read_text(encoding="utf-8"))[1])) for f in files]


def import_library(source: Path, kind: str, target: Path) -> list[tuple[Path, str]]:
    """Have KiCad turn a library of another program into footprint files in the new `target`."""
    if (found := _import_by_command(source, target)) is not None:
        return found
    lines = _run(_IMPORT, str(source), kind, str(target)).strip().splitlines()
    try:
        return [(target / f"{file}.kicad_mod", name) for file, name in json.loads(lines[-1])]
    except (IndexError, ValueError):
        raise ConvertError("KiCad found no footprints in the file") from None
