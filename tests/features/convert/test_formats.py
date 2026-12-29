from __future__ import annotations

import ast
import os
import random
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from freppy.features.convert.compare import compare
from freppy.features.convert.errors import ConvertError
from freppy.features.convert.formats import FORMATS, write
from freppy.features.convert.lands import covered, lands_of
from freppy.features.convert.model import Component
from freppy.features.convert.prove import prove
from freppy.features.convert.sources import installed
from freppy.models import Pad, PartShape

LEGACY = Path(__file__).parents[3] / "legacy" / "pcb.py"
TEXT = [n for n in FORMATS if n != "kicad"]


def fit(part, name):
    """tscircuit has no slot that stands askew."""
    if name == "tscircuit":
        part.shape.pads[6].rotation = 90
    return part


@pytest.mark.parametrize("name", TEXT)
def test_every_kind_of_pad_survives(part, name):
    fit(part, name)
    proof = prove(part, write(part, name))
    assert proof.status == "exact", (proof.reason, [p for p in proof.pads if p.worst or p.problem])
    assert proof.largest < 0.001 and not proof.missing and not proof.added


def test_kicad_reads_every_kind_of_pad(part, kicad):
    proof = prove(part, write(part, "kicad"))
    assert (proof.status, proof.judge) == ("exact", "KiCad"), proof


@pytest.mark.parametrize("name", TEXT)
def test_a_changed_file_is_caught(part, name):
    moved = fit(part, name).model_copy(deep=True)
    moved.shape.pads[1].x += 0.01
    proof = prove(part, write(moved, name))
    assert proof.status == "differs"
    assert [p.number for p in proof.pads if p.worst > 0.002] == ["2"]
    assert 0.009 < proof.largest < 0.011


def test_missing_and_renamed_pins_are_named(part):
    other = part.model_copy(deep=True)
    other.shape.pads[0].number = "K"
    del other.shape.pads[2]
    proof = compare(lands_of(part.shape), lands_of(other.shape), "test")
    assert proof.status == "differs"
    assert proof.renamed == {"1": "K"} and "3" in proof.missing


def test_the_frep_program_runs_and_means_the_same(part):
    space: dict = {}
    # The file was written a line above, so running it is safe.
    exec(write(part, "frep").text, space)  # noqa: S102
    x, y = np.meshgrid(np.linspace(-6, 10, 400), np.linspace(-5, 4, 225))
    points = np.stack([x.ravel(), y.ravel()], 1)
    regions = tuple(r for land in lands_of(part.shape) if "F" in land.sides for r in land.regions)
    inside = space["copper"]["F.Cu"].distance(points[:, 0], points[:, 1]) < 0
    assert (inside != covered(regions, points)).mean() < 0.0005


def test_the_first_freppy_draws_the_same_copper(part):
    tree = ast.parse(LEGACY.read_text(encoding="utf-8"))
    wanted = {"cube", "cylinder", "add", "translate", "triangle", "point", "part", "false", "true"}
    tree.body = [n for n in tree.body if getattr(n, "name", "") in wanted or isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") in wanted]  # fmt: skip
    space: dict = {"false": "False"}
    exec(compile(tree, "pcb.py", "exec"), space)  # noqa: S102
    exec(write(part, "pcb.py").text, space)  # noqa: S102
    item = space["every_kind_1_0"]()
    x, y = np.meshgrid(np.linspace(-6, 10, 400), np.linspace(-5, 4, 225))
    points = np.stack([x.ravel(), y.ravel()], 1)
    spots = {"X": points[:, 0] / 25.4, "Y": -points[:, 1] / 25.4, "Z": 0.0}
    inside = eval(item.shape, {**spots})
    regions = tuple(r for land in lands_of(part.shape) if "F" in land.sides for r in land.regions)
    assert (np.asarray(inside, bool) != covered(regions, points)).mean() < 0.0005


def test_names_from_a_file_cannot_leave_their_quotes(part):
    part.shape.name = 'a\n*/ import(\'x\') """ </title><script>'
    fit(part, "tscircuit")
    for name in FORMATS:
        made = write(part, name)
        assert "/" not in made.filename and "\n" not in made.filename
        if name != "kicad":
            assert prove(part, made).status == "exact", name
    assert "<script" not in write(part, "svg").text
    ast.parse(write(part, "frep").text)
    ast.parse(write(part, "pcb.py").text)


def test_a_slanted_slot_is_refused_by_tscircuit(part):
    with pytest.raises(ConvertError, match="no slot at 20 degrees"):
        write(part, "tscircuit")


def test_copper_around_an_unplated_hole_is_refused_by_tscircuit():
    pad = Pad(
        ref="", number="1", x=0, y=0, width=2, height=2, layers=["*.Cu"], drill=1, plated=False
    )
    part = Component(shape=PartShape(name="x", pads=[pad], source="made up"))
    with pytest.raises(ConvertError, match="unplated hole"):
        write(part, "tscircuit")
    assert prove(part, write(part, "svg-pcb")).status == "exact"


@pytest.mark.parametrize("name", TEXT)
def test_a_sample_of_the_installed_libraries(library, name):
    """FREPPY_CONVERT_SAMPLE sets how many footprints of each library are taken."""
    each = int(os.environ.get("FREPPY_CONVERT_SAMPLE", "0"))
    libraries = sorted(library.glob("*.pretty"))
    pick = random.Random(11)
    if not each:
        libraries = pick.sample(libraries, 25)
    found: Counter = Counter()
    for folder in libraries:
        files = sorted(folder.glob("*.kicad_mod"))
        for path in pick.sample(files, min(each or 1, len(files))):
            try:
                part = installed(f"{folder.stem}:{path.stem}")
                proof = prove(part, write(part, name))
            except ConvertError:
                found["refused"] += 1
                continue
            found[proof.status] += 1
            assert proof.status == "exact", (path.stem, proof.reason, proof.largest)
    print(f"\n{name}: {dict(found)}")
    assert found["refused"] <= 0.05 * found.total() + 1
