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
    order, files, drawing, model, parts, makers, turn, wrong, lost, unknown, holes = ask(
        app,
        ("GET", f"{base}?{q}", {}),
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
    assert drawing.json()["shapes"] and drawing.json()["lines"]
    assert holes.json()["lines"]
    assert model.content[:4] == b"glTF" and parts.json()["missing"]
    assert len(makers.json()) >= 10
    assert next(t for t in turn.json()["turns"] if t["ref"] == "Q1")["known"] == "checked"
    assert [r.status_code // 100 for r in (wrong, lost, unknown)] == [4, 4, 4]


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
