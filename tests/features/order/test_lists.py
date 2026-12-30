from __future__ import annotations

import csv
import io
import zipfile

import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.order.board import of_file
from freppy.features.order.makers import get_maker
from freppy.ingest import load
from freppy.models import Track

from .test_rules import save, schematic

pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")


@pytest.fixture
def lists(desk, tmp_path):
    """The order of the small board after `edit` changed its file, with both lists as tables."""

    def make(edit=lambda text: text, maker="jlcpcb", sheet="", **more):
        path = save(tmp_path, **more)
        path.write_text(edit(path.read_text()))
        if sheet:
            path.with_suffix(".kicad_sch").write_text(sheet)
        origin = of_file(Engine(tmp_path), path, load(path))
        order = desk.order(origin, get_maker(maker))
        outer = zipfile.ZipFile(io.BytesIO(desk.zip(origin, get_maker(maker))[1]))
        read = {}
        for name in outer.namelist():
            if name.endswith(".csv"):
                text = outer.read(name).decode("utf-8-sig")
                read[name.rsplit("-", 1)[1][:-4]] = list(csv.DictReader(io.StringIO(text)))
        return {e.id: e for e in order.entries}, read["parts"], read["placement"]

    return make


def footprint(text, ref):
    """Start and end of one footprint in a board file."""
    for start in _starts(text, "(footprint "):
        depth, i, quoted = 0, start, False
        while True:
            c = text[i]
            if c == "\\":
                i += 1
            elif c == '"':
                quoted = not quoted
            elif not quoted:
                depth += (c == "(") - (c == ")")
                if depth == 0:
                    break
            i += 1
        if f'"Reference" "{ref}"' in text[start : i + 1]:
            return start, i + 1
    raise AssertionError(ref)


def _starts(text, what):
    at = text.find(what)
    while at >= 0:
        yield at
        at = text.find(what, at + 1)


def change(ref, *pairs, more=""):
    def edit(text):
        a, b = footprint(text, ref)
        part = text[a:b]
        for old, new in pairs:
            assert old in part, (old, part[:900])
            part = part.replace(old, new, 1)
        return text[:a] + part[:-1] + more + ")" + text[b:]

    return edit


def refs(rows):
    return sorted(r for row in rows for r in row["Designator"].split(","))


MPN = '(property "MPN" "{}" (at 0 0 0) (layer "F.Fab") (hide yes) (effects (font (size 1 1))))'


def test_two_part_numbers_are_two_lines(lists):
    first, second = (
        change("R1", more=MPN.format("CAP-10V")),
        change("R2", ('"Value" "1k"', '"Value" "10k"'), more=MPN.format("CAP-50V")),
    )
    found, parts, _ = lists(lambda text: second(first(text)))
    rows = {row["Designator"]: row for row in parts}
    assert "R1" in rows and "R2" in rows
    assert rows["R1"]["Manufacturer Part #"] == "CAP-10V"
    assert "R2 (CAP-50V)" in found["numbers"].detail


@pytest.mark.parametrize("value", ['0.1", 2x5 header', 'x","P","1","2","0","bottom', "a\\nb"])
def test_a_value_does_not_move_a_part(lists, value):
    text = value.replace('"', '\\"')
    found, parts, placement = lists(change("R1", ('"Value" "10k"', f'"Value" "{text}"')))
    row = next(r for r in placement if r["Designator"] == "R1")
    assert (row["Mid X"], row["Mid Y"], row["Layer"]) == ("4.8000mm", "-5.0000mm", "Top")
    assert found["proof"].state == "fine" and refs(parts) == ["J1", "Q1", "R1", "R2"]


def test_a_part_outside_the_bom_is_left_out_and_named(lists):
    edit = change("R2", more="(attr smd exclude_from_bom)")
    found, parts, placement = lists(lambda t: edit(change("R2", ("(attr smd)", ""))(t)))
    assert "R2" not in refs(parts) + refs(placement)
    assert found["left-out"].refs == ["R2"] and "bill of materials" in found["left-out"].detail


def test_the_schematic_can_leave_a_part_out(lists):
    found, parts, _ = lists(sheet=schematic((1, {}), (2, {"bom": "no"})))
    assert "R2" not in refs(parts) and "R2" in found["left-out"].refs


def test_the_same_reference_twice_is_a_stop(lists):
    found, parts, _ = lists(change("R2", ('"Reference" "R2"', '"Reference" "R1"')))
    assert found["twice"].state == "stop" and "R1" in found["twice"].refs
    assert {"10k", "1k"} <= {row["Comment"] for row in parts}


def test_parts_that_share_a_reference_are_told_apart_by_footprint_and_place(lists):
    found, _, placement = lists(change("R2", ('"Reference" "R2"', '"Reference" "R1"')))
    entry = found["twice"]
    assert len(entry.points) == 2 and entry.detail.count("R1 (") == 2
    same = [row for row in placement if row["Designator"].startswith("R1")]
    assert len(same) == len(entry.refs) == 2
    for row in same:
        x, y = float(row["Mid X"].removesuffix("mm")), -float(row["Mid Y"].removesuffix("mm"))
        assert f"at {x:.1f}, {y:.1f} mm" in entry.detail


def test_kicads_own_placement_is_a_second_opinion(lists, monkeypatch):
    from freppy.features.order import files

    def other(board, folder):
        return [('"R1","10k",', 1.0, 1.0, 0.0, "top")]

    monkeypatch.setattr(files, "_positions", other)
    found, *_ = lists(more=[Track(net="VIN", x1=4, y1=5, x2=4, y2=6, width=0.3, layer="F.Cu")])
    assert found["proof"].state == "stop" and "KiCad" in found["proof"].detail
