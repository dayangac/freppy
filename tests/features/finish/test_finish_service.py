from __future__ import annotations

import asyncio
import io
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from finish_boards import half_done, needs_kicad
from typer.testing import CliRunner

from freppy import cli
from freppy.chat.actions import ACTIONS, ActionError
from freppy.engine import Engine
from freppy.features.finish.desk import desk_for
from freppy.features.finish.model import Options
from freppy.features.source import Source
from freppy.server.app import create_app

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
