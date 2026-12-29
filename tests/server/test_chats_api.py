import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "chat"))

from chat_helpers import DESIGN, Desk, step

from freppy.server import create_app


@pytest.fixture
async def site(tmp_path):
    (tmp_path / DESIGN).write_text("(kicad_sch)")

    def make(*steps, **options):
        desk = Desk(tmp_path, list(steps), **options)
        app = create_app(desk.engine, dist=tmp_path / "dist")
        desk.chats = app.state.chats
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        return desk, httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")

    return make


async def test_a_conversation_over_http(site):
    desk, http = site(step("One design: tiny."))
    made = await http.post("/api/chats", json={"config": {"max_cost_usd": 2}})
    assert made.status_code == 200, made.text
    url = f"/api/chats/{made.json()['id']}"
    desk.gate = asyncio.Event()
    sent = await http.post(f"{url}/messages", json={"text": "is tiny here"})
    assert (sent.json()["status"], sent.json()["title"]) == ("working", "is tiny here")
    assert (await http.post(f"{url}/messages", json={"text": "x"})).status_code == 409
    desk.gate.set()
    await desk.chats.wait(made.json()["id"])
    chat = (await http.get(url)).json()
    assert [(i["kind"], i["text"]) for i in chat["items"]] == [
        ("user", "is tiny here"), ("say", "One design: tiny."),
    ]  # fmt: skip
    listed = (await http.get("/api/chats")).json()
    assert (listed[0]["id"], listed[0]["items"]) == (chat["id"], [])
    changed = await http.patch(url, json={"title": "Mine", "design_path": DESIGN})
    assert (changed.json()["title"], changed.json()["design_path"]) == ("Mine", DESIGN)
    assert (await http.patch(url, json={"design_path": None})).json()["design_path"] is None
    assert (await http.get(url)).json()["title"] == "Mine"
    assert (await http.delete(url)).status_code == 204
    assert (await http.get(url)).status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("POST", "", {"config": {"machine": "nope"}}, 400),
        ("POST", "", {"config": {"max_cost_usd": -1}}, 400),
        ("POST", "", {"config": {"model": "a b"}}, 400),
        ("POST", "", {"design_path": "../x"}, 400),
        ("POST", "", {"other": 1}, 422),
        ("POST", "", {"run_id": "20260101-000000-abcdef"}, 404),
        ("POST", "", {"build_id": "nope"}, 404),
        ("POST", "/20260101-000000-abcdef/messages", {"text": "x"}, 404),
        ("GET", "/..%2f..", None, 404),
        ("POST", "/{id}/messages", {"text": "  "}, 400),
        ("POST", "/{id}/messages", {"text": "x" * 8001}, 400),
    ],
)
async def test_bad_requests(site, method, path, body, status):
    desk, http = site()
    if "{id}" in path:
        path = path.format(id=desk.chats.create().id)
    if body and body.get("config", {}).get("machine") == "nope":
        from freppy.machine import get_machine

        desk.engine.modules._overrides["get_machine"] = get_machine
    reply = await http.request(method, f"/api/chats{path}", json=body)
    assert reply.status_code == status, reply.text


async def test_events_replay_and_follow(site):
    desk, _ = site(step("Hello."), step("Again."))
    chat = await desk.say("hi")
    seen = []

    async def listen():
        async for event in desk.chats.subscribe(chat.id):
            seen.append(event)

    task = asyncio.create_task(listen())
    await asyncio.sleep(0.02)
    replayed = len(seen)
    assert replayed and seen[-1].chat.status == "idle"
    await desk.say("more", chat)
    await asyncio.sleep(0.02)
    assert [e.seq for e in seen] == list(range(1, len(seen) + 1))
    assert all((e.item is None) != (e.chat is None) for e in seen)
    assert all(e.chat.items == [] for e in seen if e.chat)
    later = desk.chats.subscribe(chat.id, after=replayed)
    assert (await anext(later)).seq == replayed + 1
    await later.aclose()
    await desk.chats.shutdown()
    await asyncio.wait_for(task, 1)


async def test_the_stream_has_ids_and_data(site):
    desk, _ = site(step("Hello."))
    chat = await desk.say("hi")
    from freppy.server.app import _with_pings

    stream = _with_pings(desk.chats.subscribe(chat.id))
    first = await anext(stream)
    head, data = first.strip().split("\n")
    assert head == "id: 1" and json.loads(data.removeprefix("data: "))["seq"] == 1
    await stream.aclose()


async def test_a_design_that_was_never_checked(site, tmp_path):
    desk, http = site()
    found = await http.get("/api/designs/design", params={"path": DESIGN})
    assert found.status_code == 200 and [p["ref"] for p in found.json()["parts"]] == ["U1", "R1"]
    for bad in ("../x", "nope.kicad_sch", ".freppy"):
        reply = await http.get("/api/designs/design", params={"path": bad})
        assert reply.status_code == 400, bad
    desk.world.raises["load"] = RuntimeError("broken file")
    broken = await http.get("/api/designs/design", params={"path": DESIGN})
    assert (broken.status_code, "broken file" in broken.text) == (400, True)
