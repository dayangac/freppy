from __future__ import annotations

import asyncio
import io
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from finish_boards import half_done, needs_kicad
from finish_builds import BUILD, built, plan_of, ring_with_open_b
from typer.testing import CliRunner

from freppy import cli
from freppy.author.ampacity import thin_copper
from freppy.author.toolkit import Toolkit
from freppy.chat.actions import ACTIONS, ActionError
from freppy.engine import Conflict, Engine
from freppy.features.finish.desk import desk_for
from freppy.features.finish.model import Limits, Options
from freppy.features.source import Source
from freppy.models import Track
from freppy.server.app import create_app
from tests.features.edit.boards import one_sided, poured_session

pytestmark = needs_kicad
ROUTES = {"routes": True, "vias": False, "texts": False}


@pytest.fixture
def work(tmp_path):
    half_done().save(tmp_path / "user")
    return tmp_path


async def ask(engine, method, path, body=None):
    transport = httpx.ASGITransport(app=create_app(engine))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        return await client.request(method, f"/api/x/finish{path}", json=body)


def files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


async def test_a_preview_becomes_a_copy_and_the_original_stays(work):
    engine, source = Engine(work), {"design_path": "user/half.kicad_pcb"}
    before = files(work / "user")
    seen = (await ask(engine, "POST", "/look", source)).json()
    assert [o["net"] for o in seen["open"]] == ["B"]
    assert seen["jobs"] == []
    made = (await ask(engine, "POST", "", {"source": source, "options": ROUTES})).json()
    await desk_for(engine).wait(made["id"])
    done = (await ask(engine, "GET", f"/{made['id']}")).json()
    assert done["state"] == "done", done["error"]
    assert done["report"]["left"] == [] and done["report"]["tracks"]
    assert "file" not in done["report"]
    assert files(work / "user") == before

    packed = await ask(engine, "GET", f"/{made['id']}/files.zip")
    names = zipfile.ZipFile(io.BytesIO(packed.content)).namelist()
    assert sorted(names) == ["half.kicad_pcb", "half.kicad_pro"]
    first = (await ask(engine, "POST", f"/{made['id']}/copy")).json()["copy_path"]
    again = (await ask(engine, "POST", f"/{made['id']}/copy")).json()["copy_path"]
    assert first == again == "user/half-finished/half.kicad_pcb"
    assert (work / first).read_bytes() != before["half.kicad_pcb"]
    assert files(work / "user") == before

    # Another server finds the preview again.
    seen = (await ask(Engine(work), "POST", "/look", source)).json()
    assert [j["id"] for j in seen["jobs"]] == [made["id"]]
    assert seen["jobs"][0]["copy_path"] == first


async def test_only_a_built_board_can_become_a_version(work):
    desk = desk_for(Engine(work))
    job = await desk.start(Source(design_path="user/half.kicad_pcb"), Options(texts=False))
    await desk.wait(job.id)
    with pytest.raises(Conflict, match="freppy built"):
        await desk.adopt(job.id)


async def finished(engine, options=ROUTES):
    desk = desk_for(engine)
    job = await desk.start(Source(**BUILD), Options(**options))
    job = await desk.wait(job.id)
    assert job.state == "done", job.error
    return desk, job


async def test_a_current_of_the_plan_gets_its_width_and_the_version_passes(tmp_path):
    design = ring_with_open_b()
    engine = built(tmp_path, design, plan=plan_of(design, {"B": 5.0}))
    desk, job = await finished(engine)
    assert job.report.left == []
    build = (await desk.adopt(job.id)).build_id
    assert (await desk.adopt(job.id)).build_id == build
    while not (made := engine.builds.get(build)).finished:
        await asyncio.sleep(0.05)
    assert (made.status, made.best) == ("passed", "finished")
    saved = engine.builds.design(build, "finished")
    assert saved.parts == design.parts
    assert len(saved.board.tracks) == len(design.board.tracks) + len(job.report.tracks)
    plan, machine = plan_of(design, {"B": 5.0}), engine.builds.machine_of(build, saved)
    assert thin_copper(plan, saved, machine, Toolkit()) == []


async def test_copper_too_thin_for_its_current_is_no_version(tmp_path, monkeypatch):
    design = ring_with_open_b()
    engine = built(tmp_path, design, plan=plan_of(design, {"B": 5.0}))
    monkeypatch.setattr("freppy.features.finish.desk.limits_of", lambda *_: Limits())
    desk, job = await finished(engine)
    with pytest.raises(Conflict, match="B carries 5 A but is only"):
        await desk.adopt(job.id)
    assert not job.build_id


async def test_a_wide_track_without_room_stays_open_and_says_so(tmp_path):
    design = ring_with_open_b()
    engine = built(tmp_path, design, plan=plan_of(design, {"B": 60.0}))
    _, job = await finished(engine)
    assert job.report.tracks == []
    [left] = job.report.left
    assert "60 A" in left.obstacle


async def test_a_one_sided_build_keeps_its_one_side_and_its_wire(tmp_path):
    design = one_sided().state().design
    engine = built(tmp_path, design, machine="mill-1-64", layers=1)
    _, job = await finished(engine, {"routes": True, "vias": True, "texts": False, "ground": "A"})
    assert (job.report.open, job.report.left) == ([], [])
    board = design.board
    wall = Track(x1=14, y1=0.6, x2=14, y2=15.35, width=0.3, layer="F.Cu", net="A")
    tracks = [*(t for t in board.tracks if t.net != "B"), wall]
    cut = design.model_copy(update={"board": board.model_copy(update={"tracks": tracks})})
    engine = built(tmp_path / "cut", cut, machine="mill-1-64", layers=1)
    _, job = await finished(engine, {"routes": True, "vias": True, "texts": False, "ground": "A"})
    report = job.report
    assert report.left == [] and {t.layer for t in report.tracks} == {"F.Cu"}
    assert report.track_vias == report.ground_vias == []
    assert report.judged.agrees


async def test_a_net_of_a_build_that_only_an_area_joins_gets_tracks(tmp_path):
    design = poured_session().state().design.model_copy(deep=True)
    engine = built(tmp_path, design, plan=plan_of(design, {}))
    _, job = await finished(engine)
    assert job.report.open == []
    design.board.tracks = [t for t in design.board.tracks if t.net != "GND"]
    engine = built(tmp_path / "cut", design, plan=plan_of(design, {}))
    seen = (await ask(engine, "POST", "/look", BUILD)).json()
    assert [o["net"] for o in seen["open"]] == ["GND"]
    desk, job = await finished(engine)
    assert job.report.left == [] and {t.net for t in job.report.tracks} == {"GND"}
    assert job.report.judged.agrees
    assert (await desk.adopt(job.id)).build_id


async def test_a_preview_of_a_board_that_changed_is_never_handed_out(work):
    engine, source = Engine(work), {"design_path": "user/half.kicad_pcb"}
    desk, board = desk_for(engine), work / "user" / "half.kicad_pcb"
    job = await desk.start(Source(**source), Options(**ROUTES))
    await desk.wait(job.id)
    seen = (await ask(engine, "POST", "/look", source)).json()
    assert (len(seen["jobs"]), seen["changed"]) == (1, None)
    board.write_text(board.read_text().replace("(at 20 14)", "(at 24 14)"))
    for server in (engine, Engine(work)):
        seen = (await ask(server, "POST", "/look", source)).json()
        assert seen["jobs"] == [] and seen["changed"]["routes"]
        for method, path in (("POST", "copy"), ("GET", "files.zip")):
            said = await ask(server, method, f"/{job.id}/{path}")
            assert said.status_code == 409
            assert "The board file has changed since this preview" in said.json()["detail"]
    assert not (work / "user" / "half-finished").exists()
    job = await desk.start(Source(**source), Options(**ROUTES))
    await desk.wait(job.id)
    path = (await ask(engine, "POST", f"/{job.id}/copy")).json()["copy_path"]
    assert "(at 24 14" in (work / path).read_text()


async def test_changed_rules_make_a_preview_old_too(work):
    engine = Engine(work)
    desk = desk_for(engine)
    job = await desk.start(Source(design_path="user/half.kicad_pcb"), Options(**ROUTES))
    await desk.wait(job.id)
    rules = work / "user" / "half.kicad_pro"
    # KiCad writes such things when it only opens a project.
    rules.write_text(json.dumps(json.loads(rules.read_text()) | {"meta": {"version": 3}}))
    assert [j.id for j in desk.latest(job.source)[0]] == [job.id]
    rules.write_text(rules.read_text().replace('"min_clearance": 0.15', '"min_clearance": 0.3'))
    with pytest.raises(Conflict, match="changed since"):
        desk.copy(job.id)


async def test_stopping_leaves_no_process(work):
    engine = Engine(work)
    desk = desk_for(engine)
    job = await desk.start(Source(design_path="user/half.kicad_pcb"), Options())
    await asyncio.sleep(0.4)
    assert (await desk.stop(job.id)).state == "stopped"
    assert not desk._tasks
    assert (await ask(engine, "POST", f"/{job.id}/copy")).status_code == 409


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"source": {"design_path": "../x.kicad_pcb"}}, 400),
        ({"source": {"design_path": "user/half.kicad_pcb"}, "options": {"spacing": 0}}, 422),
        ({"source": {"design_path": "user/half.kicad_pcb"},
          "options": {"routes": False, "vias": False, "texts": False}}, 400),
    ],
)  # fmt: skip
async def test_bad_requests_are_refused(work, body, status):
    assert (await ask(Engine(work), "POST", "", body)).status_code == status


@pytest.mark.parametrize("job", ["0" * 16, "..%2f..", "looks"])
async def test_unknown_previews_are_not_found(work, job):
    assert (await ask(Engine(work), "GET", f"/{job}")).status_code == 404


async def test_a_failure_says_why(work):
    engine = Engine(work)
    desk = desk_for(engine)
    job = await desk.start(Source(design_path="user/half.kicad_pcb"), Options(nets=["NOPE"]))
    done = await desk.wait(job.id)
    assert (done.state, "NOPE" in done.error) == ("failed", True)


def test_the_command_writes_a_new_folder_and_never_over_an_old_one(work):
    before, run = files(work / "user"), CliRunner().invoke
    board, out = str(work / "user" / "half.kicad_pcb"), work / "out"
    done = run(cli.app, ["finish", board, "--out", str(out)])
    assert done.exit_code == 0, done.output
    assert "1 of 1 open connections closed" in re.sub(r"\s+", " ", done.output)
    assert sorted(files(out)) == ["half.kicad_pcb", "half.kicad_pro"]
    assert files(work / "user") == before
    again = run(cli.app, ["finish", board, "--out", str(out)])
    assert again.exit_code == 2 and "not empty" in again.output


def test_the_command_can_only_look(work):
    done = CliRunner().invoke(
        cli.app, ["finish", str(work / "user"), "--out", str(work / "out"), "--look"]
    )
    assert done.exit_code == 0, done.output
    assert "B: R1.2 to R3.1" in done.output
    assert not (work / "out").exists()


def agent_for(engine):
    return SimpleNamespace(
        engine=engine, focus=lambda: "check", active_design=lambda: "user/half.kicad_pcb"
    )


async def test_the_chat_makes_a_preview_and_points_to_the_tab(work):
    action = ACTIONS["finish_board"]
    done = await action.run(agent_for(Engine(work)), action.args())
    assert "1 of 1 open connections routed" in done.summary
    assert (done.targets[0].tab, done.targets[0].design_path) == ("x-finish", "user/half.kicad_pcb")
    assert not (work / "user" / "half-finished").exists()


async def test_the_chat_says_what_went_wrong(work):
    action = ACTIONS["finish_board"]
    with pytest.raises(ActionError, match="NOPE"):
        await action.run(agent_for(Engine(work)), action.args(nets=["NOPE"]))
