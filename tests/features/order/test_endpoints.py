import asyncio

import httpx
import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.export import write_kicad_pcb
from freppy.server import create_app

from .conftest import small_board

pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="KiCad is not installed")


def ask(app, *calls):
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
            return [await c.request(m, u, **k) for m, u, k in calls]

    return asyncio.run(run())


def test_the_whole_way(tmp_path):
    write_kicad_pcb(small_board(2), tmp_path / "b.kicad_pcb")
    app = create_app(Engine(tmp_path))
    q = "design_path=b.kicad_pcb&maker=jlcpcb"
    base = "/api/x/order"
    [order] = ask(app, ("GET", f"{base}?{q}", {}))
    files, unnamed, drawing, model, parts, makers, turn, wrong, lost, unknown, holes = ask(
        app,
        ("GET", f"{base}/files?{q}&order={order.json()['id']}", {}),
        ("GET", f"{base}/files?{q}", {}),
        ("GET", f"{base}/drawing?{q}&layer=F.Cu", {}),
        ("GET", f"{base}/model?design_path=b.kicad_pcb", {}),
        ("GET", f"{base}/model/parts?design_path=b.kicad_pcb", {}),
        ("GET", f"{base}/makers?design_path=b.kicad_pcb", {}),
        ("POST", f"{base}/turn?design_path=b.kicad_pcb",
         {"json": {"maker": "jlcpcb", "ref": "Q1", "added": 180}}),
        ("GET", f"{base}?design_path=b.kicad_pcb&maker=nobody", {}),
        ("GET", f"{base}?design_path=../../etc/passwd", {}),
        ("GET", f"{base}/drawing?{q}&layer=../board", {}),
        ("GET", f"{base}/drawing?{q}&layer=Plated holes", {}),
    )  # fmt: skip
    assert order.status_code == 200, order.text
    assert order.json()["proof"]["ok"]
    assert files.content[:2] == b"PK" and "b-jlcpcb.zip" in files.headers["content-disposition"]
    assert unnamed.status_code == 422
    assert drawing.json()["shapes"] and drawing.json()["lines"]
    assert holes.json()["lines"]
    assert model.content[:4] == b"glTF" and parts.json()["missing"]
    assert len(makers.json()) >= 10
    assert next(t for t in turn.json()["turns"] if t["ref"] == "Q1")["known"] == "checked"
    assert [r.status_code // 100 for r in (wrong, lost, unknown)] == [4, 4, 4]


def test_the_download_is_what_the_page_showed(tmp_path):
    path = tmp_path / "b.kicad_pcb"
    write_kicad_pcb(small_board(2), path)
    app = create_app(Engine(tmp_path))
    q = "design_path=b.kicad_pcb&maker=jlcpcb"
    [shown] = ask(app, ("GET", f"/api/x/order?{q}", {}))
    before = f"/api/x/order/files?{q}&order={shown.json()['id']}"
    assert ask(app, ("GET", before, {}))[0].status_code == 200
    bare = small_board(2)
    bare.board.tracks = []
    path.unlink()
    write_kicad_pcb(bare, path)
    late, again = ask(app, ("GET", before, {}), ("GET", f"/api/x/order?{q}", {}))
    assert late.status_code == 409
    assert late.json()["detail"] == "The board has changed, look at the list again"
    assert again.json()["id"] != shown.json()["id"]


def test_a_turn_saved_during_a_download(tmp_path):
    write_kicad_pcb(small_board(2), tmp_path / "b.kicad_pcb")
    app = create_app(Engine(tmp_path))
    q = "design_path=b.kicad_pcb&maker=jlcpcb"
    [shown] = ask(app, ("GET", f"/api/x/order?{q}", {}))
    order = shown.json()["id"]

    async def all_at_once():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as c:
            calls = []
            for i in range(6):
                turn = {"maker": "jlcpcb", "ref": "Q1", "added": 10 * i + 5}
                calls += [
                    c.post("/api/x/order/turn?design_path=b.kicad_pcb", json=turn),
                    c.get(f"/api/x/order?{q}"),
                    c.get(f"/api/x/order/files?{q}&order={order}"),
                ]
            return await asyncio.gather(*calls)

    codes = [r.status_code for r in asyncio.run(all_at_once())]
    assert set(codes[0::3]) == {200} and set(codes[1::3]) == {200}, codes
    assert set(codes[2::3]) <= {200, 409}, codes


def test_two_desks_of_one_workspace_share_their_locks(tmp_path):
    from freppy.features.order.service import desk_for

    assert desk_for(tmp_path) is desk_for(tmp_path / ".")


def test_command_writes_one_zip_and_never_overwrites(tmp_path):
    from typer.testing import CliRunner

    from freppy.cli import app

    board = tmp_path / "b.kicad_pcb"
    write_kicad_pcb(small_board(2), board)
    args = ["order", str(board), "--maker", "pcbway", "--out", str(tmp_path / "out")]
    first = CliRunner().invoke(app, args)
    assert first.exit_code == 0, first.output
    assert (tmp_path / "out" / "b-pcbway.zip").is_file()
    again = CliRunner().invoke(app, args)
    assert again.exit_code == 2 and "already exists" in again.output
    assert not (tmp_path / ".freppy").exists()


def test_the_chat_action_is_known():
    from freppy.chat.actions import ACTIONS

    assert ACTIONS["prepare_order"].free and not ACTIONS["prepare_order"].job
