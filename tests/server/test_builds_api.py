import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import httpx
import pytest
from build_helpers import Author, candidate
from typer.testing import CliRunner

from freppy import cli
from freppy.engine import Engine
from freppy.server import create_app


@pytest.fixture
def author():
    return Author(candidate("c1"), candidate("c2", lost_because="longer"))


async def test_build_over_http(tmp_path, author):
    engine = Engine(tmp_path, author.modules())
    app = create_app(engine, dist=tmp_path / "dist")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8000") as http:
        made = await http.post(
            "/api/builds", json={"spec": "a blinky", "config": {"candidates": 2}}
        )
        assert made.status_code == 200, made.text
        url = f"/api/builds/{made.json()['id']}"
        stream = await http.get(f"{url}/events")
        assert '"type":"author"' in stream.text
        done = (await http.get(url)).json()
        assert (done["status"], done["best"]) == ("passed", "c1")
        assert [c["design"] for c in done["candidates"]] == [None, None]
        assert (await http.get("/api/builds")).json()[0]["candidates"] == []
        assert (await http.get(f"{url}/candidates/c2/design")).json()["parts"]
        assert (await http.get(f"{url}/candidates/c9/design")).status_code == 404
        board = await http.get(f"{url}/board.kicad_pcb")
        assert board.text == "(kicad_pcb)"
        assert (await http.post(f"{url}/resume")).json()["status"] == "running"
        await engine.builds.wait(done["id"])
        assert (await http.post(f"{url}/cancel")).json()["status"] == "passed"
        for bad in (
            {"spec": ""},
            {"spec": "x", "config": {"candidates": 0}},
            {"spec": "x", "a": 1},
        ):
            assert (await http.post("/api/builds", json=bad)).status_code in (400, 422)
        assert (await http.get("/api/builds/nope")).status_code == 404
        names = [m["name"] for m in (await http.get("/api/machines")).json()]
        assert "generic-fab" in names


@pytest.mark.parametrize(("command", "count"), [(["build"], 1), (["maxx", "-n", "5"], 5)])
def test_cli_builds(tmp_path, monkeypatch, author, command, count):
    monkeypatch.setattr(cli, "make_engine", lambda root: Engine(tmp_path, author.modules()))
    done = CliRunner().invoke(cli.app, [*command, "a blinky", "--seed", "3"])
    assert done.exit_code == 0, done.output
    assert author.calls[-1][2:] == (count, 3)
    assert "Best board: c1, accepted by KiCad DRC" in done.output
    build = Engine(tmp_path, author.modules()).builds.listing()[0]
    again = CliRunner().invoke(cli.app, ["resume", build.id])
    assert (again.exit_code, len(author.calls)) == (0, 2)
    author.rejects = {"c1", "c2"}
    assert CliRunner().invoke(cli.app, [*command, "a blinky"]).exit_code == 1


async def test_stop_over_http(tmp_path, author):
    author.hang = asyncio.Event()
    engine = Engine(tmp_path, author.modules())
    transport = httpx.ASGITransport(create_app(engine))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        made = (await http.post("/api/builds", json={"spec": "x"})).json()
        await author.hang.wait()
        url = f"/api/builds/{made['id']}/stop"
        assert (await http.post(url)).status_code == 200
        assert (await engine.builds.wait(made["id"])).status == "passed"
        assert (await http.post(url)).status_code == 409
        assert (await http.post("/api/builds/nope/stop")).status_code == 404


SEARCH = """
import asyncio, signal, subprocess, sys
# A shell starts background jobs with SIGINT ignored, and then no Ctrl-C would ever arrive.
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from build_helpers import Author, candidate
from freppy import cli
from freppy.engine import Engine

class Slow(Author):
    async def build(self, *args, stop, **options):
        child = subprocess.Popen(["sleep", "30"])
        print("searching", flush=True)
        while not stop():
            await asyncio.sleep(0.01)
        print("child", child.poll(), flush=True)
        child.kill()
        if sys.argv[3] == "2":
            await asyncio.sleep(30)
        return await super().build(*args, stop=stop, **options)

root = Path(sys.argv[1])
cli.make_engine = lambda _: Engine(root, Slow(candidate("c1")).modules())
cli.app(["maxx", "a blinky"])
"""


@pytest.mark.parametrize("inherited", [signal.default_int_handler, signal.SIG_IGN])
@pytest.mark.parametrize(("presses", "code", "word"), [(1, 0, "PASSED"), (2, 2, "CANCELLED")])
def test_ctrl_c_stops_the_search_and_then_cancels(tmp_path, presses, code, word, inherited):
    helpers = str(Path(__file__).parents[1] / "engine")
    before = signal.signal(signal.SIGINT, inherited)
    try:
        proc = subprocess.Popen(
            [sys.executable, "-c", SEARCH, str(tmp_path), helpers, str(presses)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
        )  # fmt: skip
    finally:
        signal.signal(signal.SIGINT, before)

    def end():
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)

    # Reading the pipe has no time limit of its own, so a stuck search is ended from outside.
    watchdog = threading.Timer(90, end)
    watchdog.start()
    out = ""
    try:
        for line in proc.stdout:
            out += line
            if presses and line.strip() in ("searching", "child None"):
                os.killpg(proc.pid, signal.SIGINT)
                presses -= 1
        proc.wait()
    finally:
        watchdog.cancel()
        end()
        proc.stdout.close()
    assert proc.returncode == code, out
    assert word in out
    assert "child None" in out
