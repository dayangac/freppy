import asyncio
import json
import threading
import time

import httpx
import pytest
import uvicorn
from engine_helpers import World, connect, design

from freppy.engine import Engine
from freppy.models import Design, Event
from freppy.server import create_app

HOST = "http://127.0.0.1:8000"


def parse(text):
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        event = Event.model_validate_json(lines["data"])
        assert lines["id"] == str(event.seq)
        events.append(event)
    return events


async def test_full_run_over_http(api):
    a = api(World(check_fix=connect()))
    run_id = await a.start()
    async with asyncio.timeout(3):
        while (await a.http.get(f"/api/runs/{run_id}")).json()["status"] != "waiting":
            await asyncio.sleep(0.01)
    url = f"/api/runs/{run_id}"
    missing = await a.http.post(f"{url}/approvals/nope", json={"approve": True})
    assert missing.status_code == 404
    done = await a.http.post(f"{url}/approvals/en-floating", json={"approve": True})
    assert done.json()["status"] == "running"
    assert (await a.engine.wait(run_id)).status == "passed"
    again = await a.http.post(f"{url}/approvals/en-floating", json={"approve": True})
    assert again.status_code == 409
    assert "detail" in again.json()

    for version, net in (("original", None), ("repaired", "VCC")):
        reply = await a.http.get(f"{url}/design", params={"version": version})
        assert Design.model_validate(reply.json()).part("U1").pin("3").net == net
    assert (await a.http.get(f"{url}/design?version=x")).status_code == 422
    assert (await a.http.get(f"{url}/facts")).json()["U1"]["mpn"] == "REG"
    report = await a.http.get(f"{url}/report.md")
    assert report.headers["content-type"].startswith("text/markdown")
    assert "PASSED ONLY WITH REPAIRS" in report.text
    assert [r["id"] for r in (await a.http.get("/api/runs")).json()] == [run_id]


async def test_sse_replay_and_after(api):
    a = api()
    run_id = await a.start(repair=False)
    await a.engine.wait(run_id)
    url = f"/api/runs/{run_id}/events"
    reply = await a.http.get(url)
    assert reply.headers["content-type"].startswith("text/event-stream")
    events = parse(reply.text)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert events[-1].type == "run_finished"
    assert parse((await a.http.get(url, params={"after": 5})).text) == events[5:]
    resumed = await a.http.get(url, headers={"Last-Event-ID": "7"})
    assert parse(resumed.text) == events[7:]
    last = await a.http.get(url, headers={"Last-Event-ID": str(len(events))})
    assert last.status_code == 204


async def test_dismiss(api):
    a = api()
    run_id = await a.start(repair=False)
    await a.engine.wait(run_id)
    url = f"/api/runs/{run_id}/findings/en-floating/dismiss"
    assert (await a.http.post(url, json={"reason": " "})).status_code == 400
    assert (await a.http.post(url, json={})).status_code == 422
    assert (await a.http.post(url, json={"reason": "ok"})).json()["status"] == "dismissed"
    assert (await a.http.get(f"/api/runs/{run_id}")).json()["status"] == "passed"


async def test_cancel(api):
    world = World()
    world.worker.block["facts"] = asyncio.Event()
    a = api(world)
    run_id = await a.start()
    reply = await a.http.post(f"/api/runs/{run_id}/cancel")
    assert reply.json()["status"] == "cancelled"


async def test_resume(api, tmp_path_factory):
    world = World(design=design(en="VCC"), raises={"review": RuntimeError("down")})
    a = api(world)
    run_id = await a.start()
    assert (await a.http.post(f"/api/runs/{run_id}/resume")).status_code == 409
    assert (await a.engine.wait(run_id)).status == "error"
    world.raises = {}
    reply = await a.http.post(f"/api/runs/{run_id}/resume")
    assert reply.json()["status"] == "running"
    assert (await a.engine.wait(run_id)).status == "passed"
    assert (await a.http.post("/api/runs/nope/resume")).status_code == 404

    outside = tmp_path_factory.mktemp("elsewhere") / "x.kicad_sch"
    outside.write_text("x")
    foreign = a.engine.create_run(outside, confine=False)
    assert (await a.http.post(f"/api/runs/{foreign.id}/resume")).status_code == 400


async def test_resume_can_go_deep_and_keeps_the_review(api):
    world = World(design=design(en="VCC"))
    a = api(world)
    run_id = await a.start()
    assert not (await a.engine.wait(run_id)).config.deep
    url = f"/api/runs/{run_id}/resume"
    assert (await a.http.post(url, json={"deep": "maybe"})).status_code == 422
    assert (await a.http.post(url, json={"dep": True})).status_code == 422
    reply = await a.http.post(url, json={"deep": True})
    assert (reply.status_code, reply.json()["config"]["deep"]) == (200, True)
    await a.engine.wait(run_id)
    calls = world.worker.calls
    assert (calls.count("review"), calls.count("facts")) == (1, 2)
    # A deep run stays deep, whatever a later call leaves out.
    for body in ({}, {"deep": False}):
        assert (await a.http.post(url, json=body)).json()["config"]["deep"]
        await a.engine.wait(run_id)


async def test_health_and_bench(api, tmp_path):
    a = api()
    health = (await a.http.get("/api/health")).json()
    assert set(health) == {"version", "workers", "kicad"}
    assert health["workers"] == ["fake"]
    results = tmp_path / "bench/results"
    results.mkdir(parents=True)
    (results / "summary.json").write_text('{"n": 1}')
    assert (await a.http.get("/api/bench")).json() == {"n": 1}


@pytest.mark.parametrize("path", ["../out.kicad_sch", "/etc/passwd", "link.kicad_sch", "linkdir/x"])
async def test_design_path_stays_in_workspace(api, tmp_path, tmp_path_factory, path):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "x").write_text("x")
    (tmp_path / "link.kicad_sch").symlink_to(outside / "x")
    (tmp_path / "linkdir").symlink_to(outside)
    reply = await api().http.post("/api/runs", json={"design_path": path})
    assert reply.status_code == 400
    assert isinstance(reply.json()["detail"], str)


@pytest.mark.parametrize(
    "path", ["/api/runs/..%2f..%2fetc", "/api/runs/nope", "/api/runs/nope/events", "/api/nothing"]
)
async def test_unknown_things_are_404(api, path):
    assert (await api().http.get(path)).status_code == 404


async def test_static_files_do_not_escape(api, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist/index.html").write_text("<p>gui</p>")
    (tmp_path / "dist/link.txt").symlink_to(tmp_path / "secret.txt")
    a = api()
    assert "gui" in (await a.http.get("/")).text
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/link.txt"):
        reply = await a.http.get(path)
        assert "secret" not in reply.text, path
        assert reply.status_code == 404


@pytest.mark.parametrize(
    "host", ["evil.test", "evil.test:8000", "127.0.0.1.evil.test", "", "a@localhost"]
)
async def test_rebinding_hosts_are_refused(api, host):
    for path in ("/api/runs", "/"):
        assert (await api().http.get(path, headers={"Host": host})).status_code == 403


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:5173", "[::1]:8000"])
async def test_loopback_hosts_are_served(api, host):
    assert (await api().http.get("/api/runs", headers={"Host": host})).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.test"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:9999"},
        {"Origin": "https://127.0.0.1:8000"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Content-Type": "text/plain"},
        {"Content-Type": "application/x-www-form-urlencoded"},
    ],
)
async def test_cross_site_posts_are_refused(api, headers):
    a = api()
    body = json.dumps({"design_path": "tiny.kicad_sch"})
    headers = {"Content-Type": "application/json"} | headers
    assert (await a.http.post("/api/runs", content=body, headers=headers)).status_code == 403
    assert a.engine.list_runs() == []


async def test_own_and_dev_origins_are_allowed(api):
    a = api(origins=["http://localhost:5173"])
    for origin in (HOST, "http://localhost:5173"):
        reply = await a.http.post(
            "/api/runs", json={"design_path": "nope"}, headers={"Origin": origin}
        )
        assert reply.status_code == 400


async def test_bad_config_is_4xx(api):
    a = api()
    for config in ({"concurrency": 0}, {"model": "--flag"}, {"surprise": 1}):
        body = {"design_path": "tiny.kicad_sch", "config": config}
        assert (await a.http.post("/api/runs", json=body)).status_code in (400, 422)


def test_live_stream_on_a_real_server(tmp_path):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")
    world = World(check_fix=connect(), design=design())
    app = create_app(Engine(tmp_path, world.modules()), dist=tmp_path)
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5) as http:
            run_id = http.post("/api/runs", json={"design_path": "tiny.kicad_sch"}).json()["id"]
            types = []
            with http.stream("GET", f"/api/runs/{run_id}/events") as stream:
                for line in stream.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    types.append(event["type"])
                    if event["type"] == "approval_requested":
                        url = f"/api/runs/{run_id}/approvals/en-floating"
                        assert http.post(url, json={"approve": True}).status_code == 200
            assert types[-1] == "run_finished"
            assert "approval_resolved" in types
    finally:
        server.should_exit = True
        thread.join(5)
    assert not thread.is_alive()
