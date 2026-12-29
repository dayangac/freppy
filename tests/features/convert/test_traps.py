import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from freppy.features.convert.formats import FORMATS, write
from freppy.features.convert.judge import JUDGE
from freppy.features.convert.lands import covered, land_of
from freppy.features.convert.prove import prove
from freppy.features.convert.readers import kicad

TSC = Path(__file__).parents[3] / "gui" / "node_modules" / ".bin" / "tsc"
NAMES = [
    "Mounting-Slot",
    "3-pin",
    "class",
    "None",
    "import",
    "await",
    "a b/c",
    "---",
    "é",
    "x\"'`${1}",
]
PAD = '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))'


def part_of(body, name="P"):
    return kicad.convert(name, f'(footprint "P" (layer "F.Cu") {body})', "test")


def test_an_old_arc_starts_from_its_centre():
    arc = '(fp_arc (start 0 0) (end 2 0) (angle 90) (layer "F.SilkS") (width 0.12))'
    points = np.array(part_of(PAD + arc).marks[0].points)
    assert np.allclose(np.hypot(*points.T), 2)
    assert np.allclose(points[[0, -1]], [(2, 0), (0, 2)])
    assert len(points) < 200


def test_a_courtyard_of_four_loose_lines_becomes_one_ring():
    ends = ((-1, -1, 1, -1), (1, 1, -1, 1), (1, -1, 1, 1), (-1, 1, -1, -1))
    lines = "".join(
        f'(fp_line (start {a} {b}) (end {c} {d}) (layer "F.CrtYd") (width 0.05))'
        for a, b, c, d in ends
    )
    part = part_of(PAD + lines)
    assert set(part.shape.courtyard) == {(-1, -1), (1, -1), (1, 1), (-1, 1)}
    assert write(part, "tscircuit").text.count("<courtyardoutline") == 1


@pytest.mark.parametrize("name", FORMATS)
def test_a_custom_pad_keeps_its_anchor_and_a_polygon_around_a_hole(name, request):
    if name == "kicad":
        request.getfixturevalue("kicad")
    tab = """(pad "2" smd custom (at 0 0) (size 1 3) (layers "F.Cu")
      (options (clearance outline) (anchor rect)) (primitives
      (gr_poly (pts (xy 0.4 -0.5) (xy 2 -0.5) (xy 2 0.5) (xy 0.4 0.5)) (width 0))))"""
    ring = """(pad "3" thru_hole custom (at 0 6) (size 1.6 1.6) (drill 0.8) (layers "*.Cu" "*.Mask")
      (options (clearance outline) (anchor circle)) (primitives
      (gr_poly (pts (xy -2 -1) (xy 2 -1) (xy 2 1) (xy -2 1)) (width 0))))"""
    part = part_of(tab + ring)
    tab_at, ring_at = (land_of(p).regions for p in part.shape.pads)
    assert covered(tab_at, np.array([(-0.4, 1.4), (1.9, 0.4), (1.9, 1)])).tolist() == [1, 1, 0]
    assert covered(ring_at, np.array([(1.9, 6.9), (1.9, 7.1)])).tolist() == [1, 0]
    proof = prove(part, write(part, name))
    assert proof.status == "exact", proof
    assert (proof.judge == JUDGE) == (name == "kicad")


@pytest.mark.parametrize("title", NAMES)
def test_any_name_gives_python_that_compiles(title):
    for name in ("frep", "pcb.py"):
        compile(write(part_of(PAD, title), name).text, "part", "exec")


@pytest.mark.parametrize("title", ["part", "cube", "cylinder", "add", "convex", "point"])
def test_a_class_does_not_hide_what_its_file_calls(title):
    text = write(part_of(PAD, title), "pcb.py").text
    assert f"class part_{title}(part):" in text


def test_any_name_gives_script_that_compiles(tmp_path):
    if not TSC.exists():
        pytest.skip("typescript is not installed")
    for i, title in enumerate(NAMES):
        part = part_of(PAD, title)
        (tmp_path / f"a{i}.tsx").write_text(write(part, "tscircuit").text, encoding="utf-8")
        (tmp_path / f"b{i}.js").write_text(write(part, "svg-pcb").text, encoding="utf-8")
    (tmp_path / "broken.tsx").write_text("export const Mounting-Slot = 1\n")
    files = sorted(p.name for p in tmp_path.iterdir())
    run = subprocess.run(
        [TSC, "--noEmit", "--noResolve", "--allowJs", "--jsx", "preserve", "--module", "esnext",
         "--moduleDetection", "force", "--pretty", "false", *files],
        cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    # TS1xxx are faults of syntax; the rest is only about types that are not installed here.
    wrong = set(re.findall(r"^(\S+?)\(.*error TS1\d{3}:", run.stdout, re.MULTILINE))
    assert wrong == {"broken.tsx"}, run.stdout[:2000]
