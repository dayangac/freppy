import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from freppy.frep import check_field, from_design
from freppy.ingest import kicad_environment
from freppy.models import Board, Design, Pad

MAC = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
CLI = shutil.which("kicad-cli") or (str(MAC) if MAC.is_file() else None)
SHAPES = ["rect", "oval", "circle", "roundrect"]


def random_pads(seed, count=120):
    rng = np.random.default_rng(seed)
    pads = []
    for i in range(count):
        w, h = (round(v, 2) for v in rng.uniform(0.4, 3, 2))
        shape = SHAPES[rng.integers(4)]
        h = w if shape == "circle" else h
        x, y = (round(v, 3) for v in rng.uniform(5, 45, 2))
        back = bool(rng.integers(2))
        pads.append(
            Pad(
                ref=f"P{i}", number="1", net=f"N{i % 40}", x=x, y=y, width=w, height=h,
                rotation=float(rng.integers(0, 360)), shape=shape,
                corner=0.25 * min(w, h) if shape == "roundrect" else 0,
                layers=["B.Cu" if back else "F.Cu"],
            )
        )  # fmt: skip
    return pads


def board_text(pads):
    lines = [
        '(kicad_pcb (version 20241229) (generator "test") (layers (0 "F.Cu" signal)',
        '(2 "B.Cu" signal) (25 "Edge.Cuts" user))',
        '(net 0 "")',
        *(f'(net {n + 1} "N{n}")' for n in range(40)),
        '(gr_rect (start 0 0) (end 50 50) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))',
    ]
    for p in pads:
        ratio = "(roundrect_rratio 0.25)" if p.shape == "roundrect" else ""
        lines.append(
            f'(footprint "t" (layer "{p.layers[0]}") (at {p.x} {p.y}) '
            f'(property "Reference" "{p.ref}" (at 0 0) (layer "F.Fab")) '
            f'(pad "1" smd {p.shape} (at 0 0 {p.rotation}) (size {p.width} {p.height}) '
            f'(layers "{p.layers[0]}") {ratio} (net {int(p.net[1:]) + 1} "{p.net}")))'
        )
    return "\n".join([*lines, ")"])


@pytest.mark.skipif(CLI is None, reason="kicad-cli is not installed")
@pytest.mark.parametrize("seed", range(3))
def test_pad_spacing_matches_kicad_drc(seed, tmp_path):
    pads = random_pads(seed)
    source, report = tmp_path / "b.kicad_pcb", tmp_path / "drc.json"
    source.write_text(board_text(pads))
    (tmp_path / "b.kicad_dru").write_text(
        "(version 1)\n(rule c (constraint clearance (min 0.2mm)))\n"
    )
    with kicad_environment() as env:
        subprocess.run(
            [CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", report, source],
            check=True, capture_output=True, timeout=120, env=env,
        )  # fmt: skip
    theirs = {}
    for v in json.loads(report.read_text())["violations"]:
        if v["type"] in ("clearance", "shorting_items"):
            refs = frozenset(re.search(r" of (P\d+)", i["description"])[1] for i in v["items"])
            found = re.search(r"actual ([\d.]+)", v["description"])
            theirs[refs] = float(found[1]) if found else 0.0

    board = Board(
        outline=[[(0, 0), (50, 0), (50, 50), (0, 50)]], layers=["F.Cu", "B.Cu"], pads=pads
    )
    design = Design(name="t", format="kicad", source="", board=board)
    ours = {}
    for f in check_field(from_design(design), 0.2):
        if f.rule in ("frep_short", "frep_clearance"):
            found = re.search(r"Gap is ([\d.]+)", f.detail)
            ours[frozenset(loc.ref for loc in f.locations)] = float(found[1]) if found else 0.0
    assert len(theirs) > 20
    assert set(ours) == set(theirs)
    for refs, value in theirs.items():
        assert ours[refs] == pytest.approx(value, abs=0.002)
