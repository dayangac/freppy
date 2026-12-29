from __future__ import annotations

import httpx
import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.server.app import create_app

from .boards import small_board

SOURCE = {"source": {"design_path": "small.kicad_pcb"}}


@pytest.fixture
def client(tmp_path):
    (tmp_path / "small.kicad_pcb").write_text("(kicad_pcb)")

    def make():
        engine = Engine(tmp_path, Modules(load=lambda path: small_board()))
        transport = httpx.ASGITransport(create_app(engine, dist=tmp_path / "dist"))
        return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")

    return make


async def test_edit_undo_and_come_back_after_a_restart(client):
    async with client() as http:
        first = (await http.post("/api/x/edit/open", json=SOURCE)).json()
        url = f"/api/x/edit/{first['id']}"
        assert not first["finished"] and first["links"]
        routed = (await http.post(f"{url}/do", json={"op": {"kind": "route"}, "at": 0})).json()
        assert routed["finished"] and routed["at"] == 1
        back = (await http.post(f"{url}/undo", json={})).json()
        assert back["design"] == first["design"]
        await http.post(f"{url}/redo", json={})
    async with client() as http:
        again = (await http.post("/api/x/edit/open", json=SOURCE)).json()
        assert again["at"] == 1 and again["design"] == routed["design"]
        fresh = (await http.post("/api/x/edit/open", json=SOURCE | {"fresh": True})).json()
        assert fresh["at"] == 0 and fresh["design"] == first["design"]


async def test_the_design_file_is_never_written(client, tmp_path):
    async with client() as http:
        sid = (await http.post("/api/x/edit/open", json=SOURCE)).json()["id"]
        await http.post(f"/api/x/edit/{sid}/do", json={"op": {"kind": "route"}})
    assert (tmp_path / "small.kicad_pcb").read_text() == "(kicad_pcb)"


@pytest.mark.parametrize(
    "op, at, status",
    [
        ({"kind": "move", "refs": ["R9"], "dx": 1}, None, 409),
        ({"kind": "move", "refs": ["R1"], "dx": 1}, 5, 409),
        ({"kind": "melt"}, None, 409),
        ({"kind": "undo"}, None, 409),
        ({"kind": "move", "refs": ["R1"], "dx": 1e9}, None, 409),
    ],
)
async def test_what_is_refused_changes_nothing(client, op, at, status):
    async with client() as http:
        first = (await http.post("/api/x/edit/open", json=SOURCE)).json()
        reply = await http.post(f"/api/x/edit/{first['id']}/do", json={"op": op, "at": at})
        assert reply.status_code == status, reply.text
        assert (await http.get(f"/api/x/edit/{first['id']}")).json()["at"] == 0


@pytest.mark.parametrize("sid", ["0" * 16, "..%2f..%2fetc", "short"])
async def test_unknown_sessions(client, sid):
    async with client() as http:
        assert (await http.get(f"/api/x/edit/{sid}")).status_code == 404
