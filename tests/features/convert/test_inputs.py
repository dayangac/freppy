from __future__ import annotations

import json
from pathlib import Path

import pytest

from freppy.features.convert.compare import compare
from freppy.features.convert.errors import ConvertError
from freppy.features.convert.formats import write
from freppy.features.convert.judge import import_library, read_footprints
from freppy.features.convert.lands import lands_of
from freppy.features.convert.sources import open_file, read_part

FILES = Path(__file__).parent / "files"


def read(name: str, part: str | None = None):
    path = FILES / name
    return read_part(open_file(path.read_bytes(), name), part)


def test_an_eagle_library():
    opened = open_file((FILES / "made_up.lbr").read_bytes(), "made_up.lbr")
    assert (opened.kind, opened.parts) == ("Eagle", ["THREE", "PLAIN"])
    part = read_part(opened, "THREE")
    pads = {p.number: p for p in part.shape.pads}
    assert part.shape.pin_names == {"1": "VCC", "2": "GND", "3": "GND"}
    assert (pads["1"].x, pads["1"].y, pads["1"].rotation) == (-2, -1, 90)
    assert pads["1"].corner == pytest.approx(0.2)
    assert "F.Paste" not in pads["2"].layers and "F.Paste" in pads["1"].layers
    # 0.8 mm drill: a quarter of it is under the smallest ring of 10 mil.
    assert (pads["4"].width, pads["4"].height) == pytest.approx((2.616, 1.308))
    assert any("Eagle's default ring" in w for w in part.shape.warnings)
    assert len(part.marks) == 2 and part.description == "Three kinds of pads"
    assert [p.layers[0] for p in read("made_up.lbr", "PLAIN").shape.pads] == ["F.Cu", "B.Cu"]


@pytest.mark.parametrize(("name", "kind"), [("made_up.lbr", "EAGLE"), ("lib.json", "EASYEDA")])
def test_kicad_reads_the_same_from_foreign_files(kicad, tmp_path, name, kind):
    """KiCad's own importers judge my readers."""
    path = FILES / name
    if kind == "EASYEDA":
        whole = json.loads((FILES / "made_up.easyeda.json").read_text())
        path = tmp_path / name
        path.write_text(json.dumps(whole["result"]["packageDetail"]["dataStr"]))
    opened = open_file(path.read_bytes(), name)
    done = import_library(path, kind, tmp_path / "out.pretty")
    assert len(done) == len(opened.parts)
    theirs = read_footprints([(p.parent, p.stem) for p, _ in done])
    for (_, title), got in zip(done, theirs, strict=True):
        proof = compare(lands_of(read_part(opened, title).shape), got, "KiCad")
        assert proof.status == "exact", (title, proof)


def test_an_eagle_library_comes_through_kicads_command(kicad_11, tmp_path):
    path = FILES / "made_up.lbr"
    opened = open_file(path.read_bytes(), path.name)
    done = import_library(path, "EAGLE", tmp_path / "out.pretty")
    assert sorted(name for _, name in done) == sorted(opened.parts)
    for file, name in done:
        theirs = lands_of(read_part(open_file(file.read_bytes(), file.name), None).shape)
        proof = compare(lands_of(read_part(opened, name).shape), theirs, "KiCad")
        assert proof.status == "exact", (name, proof)


def test_an_easyeda_component():
    part = read("made_up.easyeda.json")
    assert part.name == "MADE-UP-8" and part.shape.pin_names == {"1": "VCC"}
    pads = {p.number: p for p in part.shape.pads}
    assert (pads["1"].x, pads["1"].y) == pytest.approx((-2.54, 2.032))
    assert sorted((pads["5"].drill, pads["5"].drill_height)) == pytest.approx([1.016, 2.286])


@pytest.mark.parametrize("name", ["frep", "frep-json", "tscircuit", "svg-pcb", "pcb.py"])
def test_every_output_is_also_an_input(part, name):
    part.shape.pads[6].rotation = 90
    made = write(part, name)
    again = read_part(open_file(made.text.encode(), made.filename), None)
    assert compare(lands_of(part.shape), lands_of(again.shape), "test").status == "exact"
    if name != "pcb.py":
        assert again.shape.pin_names["1"] == "VCC"


def test_a_kicad_file_keeps_its_names_and_silkscreen(part):
    part.unproven = "not confirmed"
    made = write(part, "kicad")
    again = read_part(open_file(made.text.encode(), "x.kicad_mod"), None)
    assert again.shape.pin_names == part.shape.pin_names
    assert again.unproven == "not confirmed" and len(again.marks) == 1


ENTITY = b'<?xml version="1.0"?><!DOCTYPE eagle [<!ENTITY x SYSTEM "file:///etc/passwd">]><eagle>&x;</eagle>'
LAUGHS = b'<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><eagle>&b;</eagle>'


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("a.lbr", ENTITY, "entities"),
        ("a.lbr", LAUGHS, "entities"),
        ("a.lbr", b"<eagle><library>", "not valid XML"),
        ("a.lbr", b"\x10\x00binary", "older than version 6"),
        ("a.json", b"[" * 100_000, "not valid JSON"),
        ("a.json", b'{"a": 1}', "no part"),
        ("a.kicad_mod", b"(kicad_sch)", "not a KiCad footprint"),
        ("a.py", b"import os\nos.system('x')", "no parts"),
        ("a.tsx", b"export const A = () => <chip />", "no <footprint>"),
        ("a.exe", b"MZ", "no reader"),
        ("a", b"", "without an ending"),
        ("a.kicad_mod", b"\xff\xfe\x00", "UTF-8"),
    ],
)
def test_hostile_and_foreign_files_are_refused(name, content, why):
    with pytest.raises(ConvertError, match=why):
        read_part(open_file(content, name), None)


def test_code_in_a_part_file_never_runs(tmp_path):
    flag = tmp_path / "ran"
    code = (f"class A(part):\n   def __init__(self):\n      open({str(flag)!r}, 'w')\n"
            "      self.pad = [point(0,0,0)]\n      self.shape = cube(0,1,0,1,0,0)\n")  # fmt: skip
    frep = f"from freppy.frep import Rect\ncopper = {{'F.Cu': open({str(flag)!r}, 'w')}}\n"
    script = "const a = footprint({'1': {shape: (() => { throw 1 })(), pos: [0, 0]}})"
    for name, text in (("a.py", code), ("b.py", frep), ("c.js", script)):
        with pytest.raises(ConvertError):
            read_part(open_file(text.encode(), name), None)
    assert not flag.exists()


def test_impossible_sizes_are_refused():
    text = (FILES / "made_up.lbr").read_text()
    for bad in ("1e300", "nan", "-1", "0", "x"):
        with pytest.raises(ConvertError):
            hurt = text.replace('dx="1.5"', f'dx="{bad}"').encode()
            read_part(open_file(hurt, "a.lbr"), "THREE")
