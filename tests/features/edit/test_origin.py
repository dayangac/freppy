from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from freppy.chat.actions import ActionError
from freppy.engine import Engine
from freppy.engine.drc import export
from freppy.features.edit.actions import EditLayout, SaveEdit, edit_layout, save_edit
from freppy.features.edit.origin import CHANGED, fingerprint
from freppy.machine import get_machine
from freppy.server.app import create_app

from .boards import small_board

SOURCE = {"source": {"design_path": "user/small.kicad_pcb"}}
OPEN = "/api/x/edit/open"


@pytest.fixture
def user(tmp_path):
    engine = Engine(tmp_path)
    board = tmp_path / "user" / "small.kicad_pcb"
    export(engine.modules, small_board(), board, get_machine("jlcpcb-2layer"))
    return board


@pytest.fixture
def client(tmp_path, user):
    def make():
        app = create_app(Engine(tmp_path), dist=tmp_path / "dist")
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8000", timeout=120
        )

    return make


def in_kicad(board):
    """The user moves R3 in KiCad."""
    text = board.read_text()
    assert "(at 20 16" in text
    board.write_text(text.replace("(at 20 16", "(at 22 16"))


async def routed(http):
    first = (await http.post(OPEN, json=SOURCE)).json()
    url = f"/api/x/edit/{first['id']}"
    return url, (await http.post(f"{url}/do", json={"op": {"kind": "route"}})).json()


@pytest.mark.parametrize("restart", [True, False])
async def test_a_board_changed_in_kicad_is_told_and_not_saved_over(client, user, restart):
    async with client() as http:
        url, done = await routed(http)
        assert done["changed"] is False
        in_kicad(user)
        if not restart:
            assert (await http.get(f"{url}/at")).json()["changed"]
            assert (await http.post(f"{url}/save", json={})).status_code == 409
    async with client() as http:
        again = (await http.post(OPEN, json=SOURCE)).json()
        assert again["changed"] and again["at"] == 1
        reply = await http.post(f"{url}/save", json={})
        assert reply.status_code == 409 and CHANGED in reply.text
        assert sorted(p.name for p in user.parent.parent.iterdir()) == [".freppy", "user"]
        assert not [p for p in user.parent.iterdir() if p.is_dir()]


async def test_the_edits_can_be_kept_as_a_copy_of_the_board_they_were_made_on(client, user):
    async with client() as http:
        url, _ = await routed(http)
        in_kicad(user)
        now = user.read_bytes()
        kept = (await http.post(f"{url}/save", json={"keep": True})).json()
        assert kept["way"] == "patched"
        copy = (user.parent.parent / kept["path"]).read_text()
        assert "(at 20 16" in copy and "(segment" in copy and "(at 22 16" not in copy
        assert user.read_bytes() == now
        assert (await http.get(url)).json()["at"] == 1


async def test_start_again_takes_the_new_file(client, user):
    async with client() as http:
        url, _ = await routed(http)
        in_kicad(user)
        new = (await http.post(OPEN, json=SOURCE | {"fresh": True})).json()
        assert new["at"] == 0 and not new["changed"] and not new["steps"]
        assert next(p for p in new["design"]["parts"] if p["ref"] == "R3")["placement"]["x"] == 22
        done = (await http.post(f"{url}/do", json={"op": {"kind": "route"}})).json()
        assert done["at"] == 1 and (await http.post(f"{url}/save", json={})).status_code == 200


async def test_without_edits_the_new_file_is_shown_at_once(client, user):
    async with client() as http:
        await http.post(OPEN, json=SOURCE)
        in_kicad(user)
        new = (await http.post(OPEN, json=SOURCE)).json()
        assert not new["changed"]
        assert next(p for p in new["design"]["parts"] if p["ref"] == "R3")["placement"]["x"] == 22


async def test_a_session_from_before_this_check_is_not_trusted(client, user, tmp_path):
    async with client() as http:
        await routed(http)
    about = next((tmp_path / ".freppy" / "edit").glob("*/about.json"))
    kept = json.loads(about.read_text())
    del kept["files"]
    about.write_text(json.dumps(kept))
    async with client() as http:
        assert (await http.post(OPEN, json=SOURCE)).json()["changed"]


def test_the_limits_count_and_what_kicad_rewrites_does_not(user):
    first, project = fingerprint(user), user.with_suffix(".kicad_pro")
    tree = json.loads(project.read_text()) if project.is_file() else {"board": {"design_settings": {}}}
    project.write_text(json.dumps(tree))
    first = fingerprint(user)
    tree["meta"] = {"version": 9}
    project.write_text(json.dumps(tree, indent=4))
    assert fingerprint(user) == first
    tree["board"]["design_settings"]["rules"] = {"min_clearance": 0.3}
    project.write_text(json.dumps(tree))
    second = fingerprint(user)
    assert second != first
    user.with_suffix(".kicad_dru").write_text("(version 1)")
    assert fingerprint(user) != second


async def test_the_chat_does_not_work_on_an_older_board(tmp_path, user):
    agent = SimpleNamespace(
        engine=Engine(tmp_path), focus=lambda: "check", active_design=lambda: "user/small.kicad_pcb"
    )
    await edit_layout(agent, EditLayout(do="route"))
    in_kicad(user)
    for act, args in ((edit_layout, EditLayout(do="lock", parts=["R1"])), (save_edit, SaveEdit())):
        with pytest.raises(ActionError, match=CHANGED):
            await act(agent, args)
    assert not [p for p in user.parent.iterdir() if p.is_dir()]
