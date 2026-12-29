from __future__ import annotations

import re

import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.order.board import of_file
from freppy.features.order.files import layers_of, write_files
from freppy.features.order.lists import check_parts, check_placement
from freppy.features.order.makers import get_maker
from freppy.features.order.proof import proof_of, prove
from freppy.features.order.service import Desk
from freppy.models import Placement

from .conftest import small_board
from .faults import copy_of, edit, plant_in_files

pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")
JLC = get_maker("jlcpcb")
FAULTS = {
    "turned connector": "Placement file",
    "thin supply track": "F.Cu",
    "missing hole": "Plated holes",
    "swapped pin 1": "F.Cu, B.Cu",
    "missing layer": "B.Cu",
    "mirrored layer": "B.Cu",
    "unfilled zone": "B.Cu",
    "part missing in the parts list": "Parts list",
    "wrong side in the placement file": "Placement file",
    "outline not closed": "Edge.Cuts",
}


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    root = tmp_path_factory.mktemp("good")
    design = small_board(2)
    origin = of_file(Engine(root), root / "x.json", design)
    desk = Desk(root / "order")
    home = desk.prepared(origin)
    filled = desk.filled(origin, home)
    files = write_files(home / "board.kicad_pcb", filled, 2, JLC, "b", root / "files")
    return filled, files


def check(design, files, added=None):
    proof, _ = prove(design, files.gerbers, files.drills, layers_of(design, 2))
    lists = [check_parts(design, files.parts, JLC, files.left_out),
             check_placement(design, files.placement, JLC, files.left_out, added or {})]  # fmt: skip
    return {i.layer: i for i in proof_of([*proof.layers, *lists]).layers}


def test_good_files_have_no_fault(good):
    found = check(*good)
    assert {i.layer for i in found.values() if i.state == "fail"} == set()
    assert found["F.Silkscreen"].state == "not checked"
    assert all(i.reason for i in found.values())


@pytest.mark.parametrize("fault", FAULTS)
def test_each_planted_fault_is_found(good, fault, tmp_path):
    design, files = good
    mine = copy_of(files, tmp_path / "files")
    plant_in_files("J1", 0.4)[fault](mine)
    failed = {k: i.problem for k, i in check(design, mine).items() if i.state == "fail"}
    assert set(failed) == set(FAULTS[fault].split(", ")), failed
    assert all(failed.values())
    assert not any("could not be read" in text for text in failed.values())


@pytest.mark.parametrize("rotation", [0, 30, 270])
def test_the_placement_file_agrees_with_the_board_on_both_sides(tmp_path, rotation):
    design = small_board(2)
    design.parts[2].placement = Placement(x=15, y=5, rotation=rotation, side="bottom")
    origin = of_file(Engine(tmp_path), tmp_path / "x.json", design)
    order = Desk(tmp_path / "order").order(origin, JLC)
    rows = {i.layer: i for i in order.proof.layers}
    assert rows["Placement file"].ok, rows["Placement file"].problem
    assert rows["Placement file"].difference == 0
    assert rows["Rotation, bottom"].state == "not checked"


def test_a_checked_bottom_part_still_has_to_be_confirmed(tmp_path):
    design = small_board(2)
    design.parts[2].placement = Placement(x=15, y=5, rotation=30, side="bottom")
    origin = of_file(Engine(tmp_path), tmp_path / "x.json", design)
    desk = Desk(tmp_path / "order")
    desk.set_turn(origin, JLC, "Q1", 90)
    order = desk.order(origin, JLC)
    turn = next(t for t in order.turns if t.ref == "Q1")
    assert (turn.known, turn.added, turn.rotation) == ("checked", 90, 120)
    assert next(i for i in order.proof.layers if i.layer == "Placement file").ok
    assert next(e for e in order.entries if e.id == "turns-bottom").refs == ["Q1"]


def test_a_small_gap_in_the_outline_is_found(good, tmp_path):
    mine = copy_of(good[1], tmp_path / "files")

    def gap(text: str) -> str:
        """Shortens the last line of the edge by 0.05 mm."""
        *_, last = re.finditer(r"X(-?\d+)Y(-?\d+)D02\*\nX(-?\d+)Y(-?\d+)D01\*", text)
        x, y, x2, y2 = map(int, last.groups())
        by = [(b > a) - (b < a) for a, b in ((x, x2), (y, y2))]
        new = f"X{x}Y{y}D02*\nX{x2 - by[0] * 50_000}Y{y2 - by[1] * 50_000}D01*"
        return text[: last.start()] + new + text[last.end() :]

    edit(mine.gerbers["Edge.Cuts"], gap)
    item = check(good[0], mine)["Edge.Cuts"]
    assert item.state == "fail" and "not closed" in item.problem
