from __future__ import annotations

import csv
import io
import json
import re
import shutil
import struct
import zipfile

import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.order.board import bring_models, of_file
from freppy.features.order.files import layers_of, safe_name, table, write_files
from freppy.features.order.makers import MAKERS, get_maker
from freppy.features.order.model3d import read_nodes
from freppy.features.order.proof import prove
from freppy.features.order.ready import compare_machines
from freppy.machine import list_machines
from freppy.models import Part, Pin, Track

from .conftest import small_board

pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """The files of a four-layer board, once, because KiCad takes a second."""
    root = tmp_path_factory.mktemp("made")
    from freppy.features.order.service import Desk

    origin = of_file(Engine(root), root / "x.json", small_board(4))
    desk = Desk(root / "order")
    home = desk.prepared(origin)
    filled = desk.filled(origin, home)
    files = write_files(home / "board.kicad_pcb", filled, 4, get_maker("plain"), "b", root / "f")
    return filled, files, layers_of(filled, 4), home


def check(made, gerbers=None, drills=None, design=None):
    filled, files, wanted, _ = made
    proof, _ = prove(
        design or filled, files.gerbers | (gerbers or {}), files.drills | (drills or {}), wanted
    )
    return {i.layer: i for i in proof.layers}, proof


def test_the_files_match(made):
    layers, proof = check(made)
    assert proof.ok, [i for i in proof.layers if i.problem]
    assert len([n for n in layers if n.endswith(".Cu")]) == 4
    assert max(i.difference or 0 for i in proof.layers) < 0.005


@pytest.mark.parametrize("layer", ["F.Cu", "In2.Cu", "B.Mask", "Edge.Cuts"])
def test_a_missing_layer_fails(made, layer, tmp_path):
    layers, proof = check(made, {layer: tmp_path / "gone"})
    assert not proof.ok and layers[layer].problem == "the file is missing"


def test_swapped_layers_fail(made):
    g = made[1].gerbers
    layers, proof = check(made, {"F.Cu": g["B.Cu"], "B.Cu": g["F.Cu"]})
    assert not proof.ok and layers["F.Cu"].difference > 1 and layers["B.Cu"].difference > 1
    layers, _ = check(made, {"F.Silkscreen": g["B.Silkscreen"]})
    assert "Legend,Bot" in layers["F.Silkscreen"].problem
    layers, _ = check(made, {"In1.Cu": g["In2.Cu"], "In2.Cu": g["In1.Cu"]})
    assert not layers["In1.Cu"].ok and not layers["In2.Cu"].ok


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu", "F.Mask", "Edge.Cuts"])
def test_a_mirrored_layer_fails(made, layer, tmp_path):
    text = made[1].gerbers[layer].read_text()
    flip = tmp_path / "flip.gbr"
    flip.write_text(re.sub(r"X(-?\d+)(?=[YD])", lambda m: f"X{-int(m[1])}", text))
    layers, _ = check(made, {layer: flip})
    assert not layers[layer].ok


def test_an_unfilled_pour_fails(made, tmp_path):
    text = made[1].gerbers["In1.Cu"].read_text()
    bare = tmp_path / "bare.gbr"
    bare.write_text(re.sub(r"G36\*.*?G37\*", "", text, flags=re.DOTALL))
    layers, _ = check(made, {"In1.Cu": bare})
    assert not layers["In1.Cu"].ok and layers["In1.Cu"].difference > 1


def test_a_track_that_is_a_little_too_thin_fails(made):
    filled = made[0]
    tracks = [t.model_copy(update={"width": t.width + 0.05}) for t in filled.board.tracks]
    other = filled.model_copy(update={"board": filled.board.model_copy(update={"tracks": tracks})})
    layers, _ = check(made, design=other)
    assert layers["F.Cu"].difference == pytest.approx(0.025, abs=0.003) and not layers["F.Cu"].ok


def test_drill_faults_fail(made, tmp_path):
    drills = made[1].drills
    text = drills["PTH"].read_text()
    fewer = tmp_path / "fewer.drl"
    fewer.write_text(re.sub(r"\nX[^\n]*", "", text, count=1))
    assert "holes" in check(made, drills={"PTH": fewer})[0]["Plated holes"].problem
    bigger = tmp_path / "bigger.drl"
    bigger.write_text(text.replace("C0.300", "C0.400"))
    assert not check(made, drills={"PTH": bigger})[0]["Plated holes"].ok
    mixed = check(made, drills={"PTH": drills["NPTH"], "NPTH": drills["PTH"]})[0]
    assert not mixed["Plated holes"].ok and not mixed["Unplated holes"].ok


def test_two_layer_order_for_jlcpcb(desk, origin_of):
    origin = origin_of(2)
    order = desk.order(origin, get_maker("jlcpcb"))
    name, content = desk.zip(origin, get_maker("jlcpcb"))
    assert name == "small-board-jlcpcb.zip"
    outer = zipfile.ZipFile(io.BytesIO(content))
    inner = zipfile.ZipFile(io.BytesIO(outer.read("small-board-gerbers.zip")))
    ends = {n.rsplit(".", 1)[-1] for n in inner.namelist()}
    assert ends == {"gtl", "gbl", "gts", "gbs", "gto", "gbo", "gtp", "gbp", "gm1", "drl"}
    bom = list(csv.reader(io.StringIO(outer.read("small-board-parts.csv").decode("utf-8-sig"))))
    assert bom[0][:4] == ["Comment", "Designator", "Footprint", "JLCPCB Part #"]
    assert {r[1]: r[3] for r in bom[1:]} == {"R1": "C25804", "R2": "", "Q1": "", "J1": ""}
    assert next(r for r in bom if r[1] == "Q1")[0] == "'=1+1"
    cpl = list(csv.DictReader(io.StringIO(outer.read("small-board-placement.csv").decode())))
    assert list(cpl[0]) == ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
    row = next(r for r in cpl if r["Designator"] == "R1")
    assert row["Mid X"] == "4.8000mm" and row["Mid Y"] == "-5.0000mm" and row["Layer"] == "Top"
    entries = {e.id: e for e in order.entries}
    assert entries["proof"].state == "fine"
    assert set(entries["turns"].refs) == {"J1", "Q1"}
    assert set(entries["numbers"].refs) == {"R2", "Q1", "J1"}
    assert entries["circuit"].state == "look" and entries["current"].state == "look"


def test_one_layer_has_one_copper_file(desk, origin_of):
    order = desk.order(origin_of(1), get_maker("pcbway"))
    assert order.layers == ["F.Cu"]
    assert [i.layer for i in order.proof.layers if i.layer.endswith(".Cu")] == ["F.Cu"]
    assert next(e for e in order.entries if e.id == "proof").state == "fine"
    assert any(e.id == "one-layer" for e in order.entries)


def test_four_layers_are_named(desk, origin_of):
    order = desk.order(origin_of(4), get_maker("pcbway"))
    stack = next(e for e in order.entries if e.id == "stack")
    assert "L2 In1.Cu (GND)" in stack.detail and "L3 In2.Cu (VIN)" in stack.detail


def test_a_missing_track_stops_the_order_but_not_the_files(desk, origin_of):
    design = small_board(2)
    design.board.tracks = [t for t in design.board.tracks if t.net != "VIN"]
    origin = origin_of(2, design)
    order = desk.order(origin, get_maker("jlcpcb"))
    open_ = next(e for e in order.entries if e.id == "unrouted")
    assert open_.state == "stop" and "VIN" in open_.nets and open_.points
    assert order.entries[0].state == "stop"
    outer = zipfile.ZipFile(io.BytesIO(desk.zip(origin, get_maker("jlcpcb"))[1]))
    assert b"Not ready" in outer.read("read-me.txt")


def test_a_wire_link_is_named_and_not_bought(desk, origin_of):
    design = small_board(1)
    design.board.tracks = [t for t in design.board.tracks if t.net != "OUT"]
    ends = [(5.6, 7), (9, 7)]
    from .conftest import hole

    for i, (x, y) in enumerate(ends, 1):
        design.board.pads.append(hole("W1", str(i), "OUT", x, y, 0.8))
        design.board.tracks.append(Track(net="OUT", x1=x, y1=5, x2=x, y2=y, width=0.3, layer="F.Cu"))  # fmt: skip
    design.board.tracks.append(Track(net="OUT", x1=9, y1=5, x2=14, y2=2.6, width=0.3, layer="F.Cu"))
    design.board.tracks.append(
        Track(net="OUT", x1=14, y1=2.6, x2=14, y2=4, width=0.3, layer="F.Cu")
    )
    design.parts.append(
        Part(
            ref="W1",
            value="wire link",
            pins=[Pin(number=n, net="OUT") for n in "12"],
            joined=[["1", "2"]],
            placement={"x": 5.6, "y": 7},
        )
    )
    order = desk.order(origin_of(1, design), get_maker("jlcpcb"))
    entries = {e.id: e for e in order.entries}
    assert entries["links"].refs == ["W1"]
    assert "OUT" not in entries["unrouted"].nets
    assert "W1" not in {t.ref for t in order.turns}


def test_a_rotation_is_kept_after_the_user_checked_it(desk, origin_of):
    origin, maker = origin_of(2), get_maker("jlcpcb")
    before = next(t for t in desk.order(origin, maker).turns if t.ref == "Q1")
    desk.set_turn(origin, maker, "Q1", 90)
    after = next(t for t in desk.order(origin, maker).turns if t.ref == "Q1")
    assert (before.known, after.known) == ("", "checked")
    assert after.rotation == (before.rotation + 90) % 360
    # Another maker has another convention.
    other = next(t for t in desk.order(origin, get_maker("pcbway")).turns if t.ref == "Q1")
    assert other.known == "" and other.rotation == before.rotation
    desk.set_turn(origin, maker, "Q1", None)
    assert next(t for t in desk.order(origin, maker).turns if t.ref == "Q1") == before


def test_the_model_names_parts_without_one(desk, origin_of):
    path, info = desk.model(origin_of(2))
    assert path.read_bytes()[:4] == b"glTF"
    assert {m.ref for m in info.missing} == {"R1", "R2", "Q1", "J1"}
    assert info.missing[0].why == "its footprint names no 3D model"


def test_models_outside_the_project_are_not_copied(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "secret.step").write_text("x")
    (tmp_path / "project" / "own.step").write_text("x")
    board = tmp_path / "work" / "board.kicad_pcb"
    board.parent.mkdir()
    board.write_text('(model "${KIPRJMOD}/../secret.step")(model "${KIPRJMOD}/own.step")')
    bring_models(board, tmp_path / "project", tmp_path / "home")
    assert len(list((board.parent / "models").iterdir())) == 1
    assert "../secret.step" in board.read_text() and "home/models/1.step" in board.read_text()


def test_makers_are_compared_with_places():
    design = small_board(2)
    design.board.tracks[1].width = 0.05
    found = {r.name: r for r in compare_machines(design, list_machines())}
    limit = next(x for x in found["jlcpcb-2layer"].limits if "thin" in x.title)
    assert "0.05 mm" in limit.detail and limit.nets == ["OUT"] and limit.points
    assert not any(r.ok for r in found.values())


def test_the_source_is_never_written(tmp_path, desk):
    origin = of_file(Engine(tmp_path), tmp_path / "x.json", small_board(2))
    home = desk.prepared(origin)
    source = tmp_path / "mine" / "mine.kicad_pcb"
    source.parent.mkdir()
    shutil.copyfile(home / "board.kicad_pcb", source)
    before = source.read_bytes()
    from freppy.ingest import load

    own = of_file(Engine(tmp_path), source, load(source))
    assert desk.order(own, get_maker("plain")).proof.ok
    assert source.read_bytes() == before and [p.name for p in source.parent.iterdir()] == [
        "mine.kicad_pcb"
    ]


def test_cells_and_names_are_safe():
    assert table(("a",), [["=cmd()"], ["-5.0"], ["a\nb"]]) == "a\r\n'=cmd()\r\n-5.0\r\na b\r\n"
    assert safe_name("../../Übung 1/ä") == "bung-1"
    assert all(p.read for m in MAKERS.values() for p in m.pages)


def test_a_part_with_an_empty_node_has_no_3d_model():
    tree = {
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"children": [1, 3, 4]},
            {"name": "R1", "children": [2]},
            {"mesh": 0},
            {"name": "M1"},
            {"name": "=>[0:1]", "mesh": 0},
        ],
    }
    text = json.dumps(tree).encode()
    head = b"glTF" + struct.pack("<II", 2, 0) + struct.pack("<I", len(text)) + b"JSON"
    assert read_nodes(head + text) == ["R1"]


def test_makers_have_names_that_people_know():
    found = {r.name: r for r in compare_machines(small_board(4), list_machines())}
    assert found["jlcpcb-4layer"].title == "JLCPCB, 4 layers"
    assert found["jlcpcb-2layer"].layers == 2
    for r in found.values():
        said = " ".join([r.title, *(x.title + x.detail for x in r.limits)])
        assert not any(name in said for name in found), said
