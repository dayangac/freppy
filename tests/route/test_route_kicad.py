import json
import shutil
from pathlib import Path

import pytest
from route_boards import generated

from freppy.export import write_kicad_pcb
from freppy.ingest import run_kicad_cli
from freppy.machine import get_machine
from freppy.route import route, verify

MAC = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
CLI = shutil.which("kicad-cli") or (MAC if Path(MAC).exists() else None)
pytestmark = pytest.mark.skipif(CLI is None, reason="KiCad is not installed")
IGNORED = {"lib_footprint_issues", "lib_footprint_mismatch"}


def drc(design, machine, folder: Path):
    board = folder / "board.kicad_pcb"
    write_kicad_pcb(design, board, machine)
    out = folder / "drc.json"
    run_kicad_cli(["pcb", "drc", "--severity-all", "--format", "json"], board, out)
    report = json.loads(out.read_text())
    faults = [v["type"] for v in report["violations"] if v["type"] not in IGNORED]
    return faults, len(report["unconnected_items"])


@pytest.mark.parametrize(
    ("name", "count"), [("jlcpcb-2layer", 10), ("oshpark-2layer", 16), ("mill-1-64", 3)]
)
def test_kicad_accepts_a_complete_board(name, count, tmp_path):
    machine = get_machine(name)
    result = route(generated(count, seed=1), machine)
    assert result.complete
    assert drc(result.design, machine, tmp_path) == ([], 0)


def test_kicad_and_the_check_agree_on_a_short(tmp_path):
    machine = get_machine("oshpark-2layer")
    design = route(generated(6, seed=1), machine).design
    track = design.board.tracks[0]
    other = next(p for p in design.board.pads if p.net != track.net and track.layer in p.layers)
    track.x2, track.y2 = other.x, other.y
    faults, _ = drc(design, machine, tmp_path)
    assert faults and not verify(design, machine)[0]
