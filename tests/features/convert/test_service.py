from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from freppy.author.symbols import Symbol, SymbolPin
from freppy.cli import app as cli
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.convert.action import ConvertPart, convert_part
from freppy.features.convert.batch import convert_all, loaders
from freppy.features.convert.checks import check, turns
from freppy.features.convert.errors import ConvertError
from freppy.features.convert.formats import write
from freppy.features.convert.service import Desk, Ref
from freppy.features.convert.shelf import KEEP, Shelf
from freppy.models import Pad
from freppy.parts import load_part, search_parts, use_project
from freppy.review import FakeWorker
from freppy.server import create_app

FILES = Path(__file__).parent / "files"
BASE = "/api/x/convert"


@pytest.fixture(autouse=True)
def _no_project_left():
    yield
    use_project(None)


def sheet_tests():
    """The made-up datasheet of the tests for `freppy.parts`."""
    path = Path(__file__).parents[2] / "parts" / "test_datasheet.py"
    spec = importlib.util.spec_from_file_location("sheet_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ask(app, *calls):
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
            out = []
            for url, body in calls:
                out.append(await (c.get(url) if body is None else c.post(url, json=body)))
            return out

    return asyncio.run(run())


def dropped(path: Path) -> dict:
    return {"name": path.name, "base64": base64.b64encode(path.read_bytes()).decode()}


def test_from_a_dropped_file_to_code(tmp_path):
    app = create_app(Engine(tmp_path))
    (file,) = ask(app, (f"{BASE}/file", dropped(FILES / "made_up.lbr")))
    found = file.json()
    assert (found["kind"], found["parts"]) == ("Eagle", ["THREE", "PLAIN"])
    ref = {"file": found["file"], "part": "THREE"}
    part, made, wrong, both, gone, bad = ask(
        app,
        (f"{BASE}/part", {"ref": ref}),
        (f"{BASE}/write", {"ref": ref, "format": "svg-pcb"}),
        (f"{BASE}/write", {"ref": ref, "format": "gerber"}),
        (f"{BASE}/compare", {"a": ref, "b": {**ref, "part": "PLAIN"}}),
        (f"{BASE}/part", {"ref": {"file": "../../etc", "part": "x"}}),
        (f"{BASE}/file", {"name": "a.lbr", "base64": "%%%"}),
    )
    view = part.json()
    assert [p["number"] for p in view["pads"]] == ["1", "2", "3", "4", "5", ""]
    assert view["pads"][0]["name"] == "VCC" and view["picture"]["copper"]
    assert made.json()["proof"]["status"] == "exact"
    assert wrong.status_code == 400 and "choose one of" in wrong.json()["detail"]
    assert both.json()["proof"]["status"] == "differs"
    assert sorted(both.json()["proof"]["added"]) == ["A", "K"]
    assert (gone.status_code, bad.status_code) == (400, 400)


def test_a_reference_names_exactly_one_thing():
    for wrong in ({}, {"source": "a:b", "file": "x"}, {"source": "a:b", "extra": 1}):
        with pytest.raises(ValueError):
            Ref(**wrong)


def test_my_parts_are_found_and_never_replaced_silently(tmp_path, part, kicad):
    use_project(tmp_path)
    shelf = Shelf(tmp_path)
    assert shelf.save(part, "my part/..//x") == "project:my_part_.._x"
    assert search_parts("my_part_.._x")[0].source == "project:my_part_.._x"
    assert load_part("project:my_part_.._x").pin_names["1"] == "VCC"
    with pytest.raises(ConvertError, match="already have"):
        shelf.save(part, "MY_part_.._x")
    part.shape.pads.pop()
    shelf.save(part, "my_part_.._x", replace=True)
    assert len(load_part("project:my_part_.._x").pads) == len(part.shape.pads)
    assert [p.name for p in (tmp_path / ".freppy/parts").iterdir()] == ["project.pretty"]


def test_an_unconfirmed_part_says_so_until_a_person_confirms(tmp_path, part, kicad):
    use_project(tmp_path)
    part.unproven = "read from a datasheet, not confirmed by a person"
    Shelf(tmp_path).save(part, "sheet")
    assert part.unproven in load_part("project:sheet").warnings
    Shelf(tmp_path).save(part, "sheet", replace=True, confirmed=True)
    assert part.unproven not in load_part("project:sheet").warnings


def test_the_shelf_keeps_the_newest_files_only(tmp_path):
    shelf = Shelf(tmp_path)
    keys = [shelf.put(str(i).encode(), "../../a.json") for i in range(KEEP + 5)]
    assert len(list(shelf.files.iterdir())) == KEEP
    assert shelf.get(keys[-1]) == (str(KEEP + 4).encode(), "a.json")
    with pytest.raises(ConvertError):
        shelf.get("../" + keys[-1])


def test_a_library_goes_on_after_a_part_that_fails(tmp_path, part):
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "bad.kicad_mod").write_text("(footprint")
    made = write(part, "svg-pcb")
    (folder / made.filename).write_text(made.text)
    (folder / "notes.txt").write_text("no part")
    summary = convert_all(loaders(str(folder)), "svg-pcb", tmp_path / "out")
    assert dict(summary.counts) == {"refused": 1, "exact": 1}
    again = convert_all(loaders(str(folder)), "svg-pcb", tmp_path / "out")
    assert "already exists" in " ".join(r.reason for r in again.rows)


def test_a_library_for_kicad_is_judged_in_one_go(tmp_path, kicad):
    summary = convert_all(loaders(str(FILES / "made_up.lbr")), "kicad", tmp_path / "out")
    assert dict(summary.counts) == {"exact": 2}


def test_the_command(tmp_path):
    run = CliRunner().invoke
    file = str(FILES / "made_up.lbr")
    one = run(cli, ["convert", file, "--part", "PLAIN", "--to", "tscircuit"])
    assert one.exit_code == 0 and "<smtpad" in one.output
    many = run(cli, ["convert", file, "--to", "svg", "--out", str(tmp_path / "o")])
    assert many.exit_code == 0 and "2 exact" in many.output
    assert run(cli, ["convert", file, "--to", "svg"]).exit_code == 2
    assert run(cli, ["convert", "nothing_here", "--to", "svg"]).exit_code == 2
    legacy = "legacy:Hall_SOT23"
    same = run(cli, ["convert", legacy, "--compare", legacy])
    assert same.exit_code == 0 and "The copper is the same" in same.output
    other = run(cli, ["convert", legacy, "--compare", "legacy:SOT23"])
    assert other.exit_code in (1, 2) and "The copper is the same" not in other.output


def test_the_chat_writes_a_new_file_and_says_what_was_proven(tmp_path):
    use_project(tmp_path)
    agent = SimpleNamespace(engine=Engine(tmp_path), active_design=lambda: "none.json")
    args = ConvertPart(part="legacy:Hall_SOT23", to="tscircuit")
    first = asyncio.run(convert_part(agent, args))
    path = tmp_path / first.data["file"]
    assert path.parent == tmp_path / "converted" and "<footprint>" in path.read_text()
    assert first.data["proof"].startswith("the copper is the same")
    assert asyncio.run(convert_part(agent, args)).data["file"] == first.data["file"]
    path.write_text("mine")
    second = asyncio.run(convert_part(agent, args))
    assert second.data["file"] != first.data["file"] and path.read_text() == "mine"


def test_a_part_of_a_design_in_the_workspace(tmp_path):
    from freppy.export import write_kicad_pcb
    from tests.features.order.conftest import small_board

    write_kicad_pcb(small_board(2), tmp_path / "b.kicad_pcb")
    desk = Desk(Engine(tmp_path))
    part = desk.part(Ref(design="b.kicad_pcb", part="Q1"))
    assert [p.number for p in part.shape.pads] == ["1", "2", "3"]
    with pytest.raises(ValueError):
        desk.part(Ref(design="../b.kicad_pcb", part="Q1"))


def ring(numbers, back=False):
    spots = [(-2, -1), (-2, 0), (-2, 1), (2, 1), (2, 0), (2, -1)]
    layers = ["B.Cu"] if back else ["F.Cu", "F.Mask", "F.Paste"]
    return [Pad(ref="", number=n, x=x, y=y, width=1, height=0.5, layers=layers)
            for n, (x, y) in zip(numbers, spots, strict=True)]  # fmt: skip


def test_the_direction_of_the_numbers():
    assert turns(ring("123456")) == 1
    assert turns(ring("654321")) == -1
    assert turns(ring("132546")) == 0
    row = [Pad(ref="", number=str(i), x=i, y=0, width=1, height=1, layers=[]) for i in range(1, 9)]
    assert turns(row) == 0


def test_what_people_complain_about(part):
    part.shape.pads = ring("654321")
    part.shape.pads[0].layers = ["F.Cu", "F.Mask"]
    part.shape.pin_names = {"1": "A", "2": "K"}
    part.shape.warnings = ["no courtyard, pad extent plus 0.25 mm is used"]
    symbol = Symbol(source="x:D", name="D", pins=[
        SymbolPin(number="1", name="K"), SymbolPin(number="2", name="A"),
        SymbolPin(number="7", name="NC")])  # fmt: skip
    found = {c.id: c for c in check(part, symbol)}
    assert found["polarity"].state == "fault" and found["polarity"].pads == ["1", "2"]
    assert found["pins"].state == "fault" and found["pins"].pads == ["7"]
    assert found["pads"].pads == ["3", "4", "5", "6"]
    assert found["mirrored"].state == found["courtyard"].state == found["paste"].state == "look"
    assert found["paste"].pads == ["6"] and found["mask"].state == "ok"


def test_vias_inside_a_pad_need_no_opening_of_their_own(part):
    big = Pad(ref="", number="9", x=0, y=0, width=3, height=3, layers=["F.Cu", "F.Mask", "F.Paste"])
    via = Pad(ref="", number="9", x=1, y=1, width=0.5, height=0.5, corner=0.25, shape="circle",
              layers=["*.Cu"], drill=0.2)  # fmt: skip
    part.shape.pads = [big, via]
    assert {c.id: c.state for c in check(part)}["mask"] == "ok"
    via.x = 4
    assert {c.id: c.pads for c in check(part)}["mask"] == ["9"]


def test_the_packages_of_kicad_are_not_called_mirrored(library):
    from freppy.features.convert.sources import installed

    for name in ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Package_QFP:LQFP-48_7x7mm_P0.5mm"):
        assert {c.state for c in check(installed(name))} == {"ok"}


def test_a_datasheet_shows_its_price_first_and_stays_unconfirmed(tmp_path, kicad):
    made = sheet_tests()
    pdf = made.write_pdf(tmp_path / "acme.pdf", made.PAGES)
    worker = FakeWorker(lambda *a, **k: made.REPLY)
    app = create_app(Engine(tmp_path / "w", Modules(make_worker=lambda config: worker)))
    (tmp_path / "w").mkdir(exist_ok=True)
    (kept, plan, wrong) = ask(
        app,
        (f"{BASE}/sheet/file", dropped(pdf)),
        (f"{BASE}/sheet/plan", {"file": "x", "package": "SOIC-8"}),
        (f"{BASE}/sheet/plan", {"file": "x", "package": "a box"}),
    )
    assert plan.json()["low"] < plan.json()["high"] and wrong.status_code == 400
    file = kept.json()["file"]
    (read, no_pdf) = ask(
        app,
        (f"{BASE}/sheet/read", {"file": file, "package": "SOIC-8"}),
        (f"{BASE}/sheet/file", dropped(FILES / "made_up.lbr")),
    )
    assert no_pdf.status_code == 400
    got = read.json()
    assert read.status_code == 200, got
    (view,) = ask(app, (f"{BASE}/part", {"ref": {"file": got["file"], "part": got["part"]}}))
    assert "not confirmed" in view.json()["unproven"] and view.json()["origin"] == "datasheet"
    assert len(view.json()["pads"]) == 8 and json.dumps(got["quotes"])
