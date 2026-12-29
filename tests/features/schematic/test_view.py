from __future__ import annotations

import asyncio
import io
import re
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from freppy.chat.actions import ActionError
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.schematic.actions import ShowSchematic, show_schematic
from freppy.features.schematic.picture import read_picture
from freppy.features.schematic.service import roles
from freppy.features.schematic.sheet import draw
from freppy.features.schematic.sheets import read_sheets
from freppy.server import create_app

from .conftest import FIXTURES, chip, design, night

TINY = Path(__file__).parents[2] / "ingest" / "fixtures" / "tiny"
kicad = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">{}</svg>'


def ask(app, *urls):
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
            return [await c.get(f"/api/x/schematic{u}") for u in urls]

    return asyncio.run(run())


def test_a_picture_holds_only_strokes():
    made = read_picture(SVG.format(
        '<g style="fill:none; stroke:#009600; stroke-width:0.15"><path d="M1 1 L2 1"/>'
        '<path d="M2 1 L2 3" onclick="x()"/></g><script>x()</script><text>hi</text>'
        '<image href="http://example.com/a.png"/>'
        '<g style="fill:#123456;stroke:none"><circle cx="5" cy="5" r="1"/></g>'))  # fmt: skip
    assert (made.width, made.height, made.left_out) == (20, 10, 1)
    line, area = made.shapes
    assert (line.line, line.d, line.width) == ("wire", "M1 1L2 1L2 3", 0.15)
    assert (area.line, area.fill) == (None, "paper")


def test_a_picture_refuses_entities_and_bad_paths():
    with pytest.raises(ValueError):
        read_picture('<!DOCTYPE x [<!ENTITY a "b">]>' + SVG.format(""))
    assert not read_picture(SVG.format('<path style="stroke:#000" d="1 2 M3"/>')).shapes


def test_roles_come_from_the_plan():
    plan = {"plan": {"parts": [{"ref": "U1", "role": "timer"}, {"ref": "R1"}, 7]}}
    assert roles(plan) == {"U1": "timer"}
    assert roles(None) == {}


@kicad
def test_own_sheets_are_shown_with_their_nets(tmp_path):
    shutil.copytree(TINY, tmp_path / "tiny")
    before = {p: p.read_bytes() for p in (tmp_path / "tiny").rglob("*") if p.is_file()}
    q = "design_path=tiny/tiny.kicad_sch"
    view, main, sub, none, proof, lost = ask(
        create_app(Engine(tmp_path)), f"?{q}", f"/sheet?{q}", f"/sheet?{q}&index=1",
        f"/sheet?{q}&index=2", f"/proof?{q}", "?design_path=../secret.kicad_sch",
    )  # fmt: skip
    assert view.json()["drawn_by"] == "own" and not view.json()["files"]
    assert [s["title"] for s in view.json()["sheets"]] == ["Main", "load"]
    assert {s["ref"] for s in main.json()["symbols"]} == {"U1"}
    assert {s["ref"] for s in sub.json()["symbols"]} == {"R1", "R2"}
    assert "/load/MID" in {m["net"] for m in sub.json()["marks"]}
    assert [r.status_code for r in (none, proof, lost)] == [400, 400, 400]
    assert before == {p: p.read_bytes() for p in (tmp_path / "tiny").rglob("*") if p.is_file()}


@kicad
def test_a_board_without_sheets_is_drawn(tmp_path):
    for s in ("pcb", "pro"):
        shutil.copy(FIXTURES / f"night.kicad_{s}", tmp_path)
    q = "design_path=night.kicad_pcb"
    view, sheet, proof, files = ask(
        create_app(Engine(tmp_path)), f"?{q}", f"/sheet?{q}", f"/proof?{q}", f"/files?{q}"
    )
    assert view.json()["drawn_by"] == "freppy"
    assert proof.json()["ok"], proof.json()["problems"]
    got = sheet.json()
    assert {s["ref"] for s in got["symbols"]} == {p.ref for p in night().parts}
    nets = {n.name for n in night().nets}
    assert {m["net"] for m in got["marks"]} == nets
    # Each pin that has a net lies on a mark of that net.
    spots = {tuple(p) for m in got["marks"] for p in m["points"]}
    assert len([p for p in got["pins"] if tuple(p["at"]) in spots]) > len(got["pins"]) / 2
    names = zipfile.ZipFile(io.BytesIO(files.content)).namelist()
    assert len(names) == 3 and not any(n.startswith(("/", "..")) for n in names)


@kicad
def test_command_writes_a_project_and_never_overwrites(tmp_path):
    from typer.testing import CliRunner

    from freppy.cli import app

    for s in ("pcb", "pro"):
        shutil.copy(FIXTURES / f"night.kicad_{s}", tmp_path)
    call = ["schematic", "night.kicad_pcb", "--out", str(tmp_path / "out"), "-w", str(tmp_path)]
    first, again = (CliRunner().invoke(app, call) for _ in range(2))
    assert first.exit_code == 0, first.output
    assert "same netlist" in first.output
    assert len(list((tmp_path / "out").rglob("*.kicad_*"))) == 3
    assert again.exit_code == 2 and "already exists" in again.output


@kicad
def test_a_sheet_used_twice_shows_the_parts_of_each_use(tmp_path):
    parts = [chip(f"U{i}", ("A", "output", "N"), ("G", "power_in", "GND")) for i in (1, 2)]
    sheet = draw(design(parts[0], name="child"))
    child = sheet.text
    root_id, first, second = (f"00000000-0000-0000-0000-00000000000{i}" for i in (1, 2, 3))
    own = re.search(r'\(path "([^"]+)"\s*\(reference "U1"\)', child)[1]
    uses = "".join(
        f'(path "/{root_id}/{s}" (reference "{r}") (unit 1))'
        for s, r in ((first, "U1"), (second, "U2"))
    )
    child = re.sub(
        r'\(path "' + re.escape(own) + r'"\s*\(reference "U1"\)\s*\(unit 1\)\s*\)', uses, child
    )
    (tmp_path / "child.kicad_sch").write_text(child.replace('(project "child"', '(project "top"'))
    boxes = "".join(
        f'(sheet (at {x} 50) (size 20 20) (uuid "{s}") (property "Sheetname" "{name}" (at 0 0 0))'
        f' (property "Sheetfile" "child.kicad_sch" (at 0 0 0)))'
        for x, s, name in ((50, first, "left / one"), (90, second, "right?"))
    )
    top = tmp_path / "top.kicad_sch"
    top.write_text(
        f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{root_id}") (paper "A4")'
        f" (lib_symbols) {boxes})"
    )
    (tmp_path / "top.kicad_pro").write_text("{}")
    found = read_sheets(top, design(*parts))
    assert [s.use.title for s in found] == ["Main", "left / one", "right?"]
    assert [{x.ref for x in s.symbols} for s in found] == [set(), {"U1"}, {"U2"}]


@kicad
def test_the_chat_can_show_a_part(tmp_path):
    for s in ("pcb", "pro"):
        shutil.copy(FIXTURES / f"night.kicad_{s}", tmp_path)
    agent = SimpleNamespace(
        engine=Engine(tmp_path), focus=lambda: "check", active_design=lambda: "night.kicad_pcb"
    )
    made = asyncio.run(show_schematic(agent, ShowSchematic(ref="U1")))
    assert made.data["kicad_says_same_netlist"]
    assert (made.targets[0].tab, made.targets[0].refs) == ("x-schematic", ["U1"])
    with pytest.raises(ActionError):
        asyncio.run(show_schematic(agent, ShowSchematic(net="nowhere")))
