import asyncio
import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from make_boards import one_sided, two_sided
from typer.testing import CliRunner

from freppy.chat.actions import ACTIONS, ActionError
from freppy.cli import app as cli
from freppy.engine import Engine
from freppy.export import write_kicad_pcb
from freppy.features.make.actions import MillBoard, mill_board
from freppy.server import create_app


@pytest.fixture
def shop(tmp_path):
    write_kicad_pcb(one_sided(0.3), tmp_path / "tight.kicad_pcb")
    write_kicad_pcb(two_sided(), tmp_path / "good.kicad_pcb")
    return tmp_path


def ask(root, *calls):
    async def run():
        transport = httpx.ASGITransport(app=create_app(Engine(root)))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return [await client.request(method, f"/api/x/make{path}", json=body)
                    for method, path, body in calls]  # fmt: skip

    return asyncio.run(run())


def order(name, **setup):
    return "POST", "", {"source": {"design_path": name}, "setup": setup}


def test_options_name_a_source_for_every_default(shop):
    (got,) = ask(shop, ("GET", "/options", None))
    found = got.json()
    assert found["mods"] == "https://modsproject.org/"
    assert all(t["source"].startswith("https://") for t in found["tools"] + found["cutters"])
    for m in found["machines"]:
        assert m["writes"] is None or "https://" in m["source"]
    assert {"passes", "depth", "hole_step", "cut_step", "below", "tabs", "lift"} <= {
        *found["sources"]
    }


def test_make_and_download(shop):
    before = (shop / "good.kicad_pcb").read_bytes()
    (got,) = ask(shop, order("good.kicad_pcb", machine="grbl"))
    made = got.json()
    assert got.status_code == 200
    assert [r["ok"] == r["total"] for r in made["reach"]] == [True, True]
    names = [f["name"] for f in made["files"]]
    base = f"/{made['id']}"
    one, pack, *bad = ask(
        shop, ("GET", f"{base}/files/{names[0]}", None), ("GET", f"{base}/files.zip", None),
        ("GET", f"{base}/files/made.json", None), ("GET", f"{base}/files/..%2F..%2Fgood", None),
        ("GET", "/0000000000000000/files.zip", None), ("GET", "/..%2F..%2Fx/files.zip", None),
    )  # fmt: skip
    assert one.content.startswith(b"\x89PNG")
    assert one.headers["content-type"] == "image/png"
    packed = zipfile.ZipFile(io.BytesIO(pack.content)).namelist()
    assert {*names} < {*packed} and "made.json" not in packed
    assert [b.status_code for b in bad] == [404] * 4
    assert (shop / "good.kicad_pcb").read_bytes() == before


def test_wrong_orders_are_refused_with_a_reason(shop):
    got = ask(shop, order("good.kicad_pcb", machine="x"), order("none.kicad_pcb"),
              order("../x.kicad_pcb"), order("good.kicad_pcb", depth=-1))  # fmt: skip
    assert all(400 <= g.status_code < 500 for g in got)
    assert all(isinstance(g.json()["detail"], str) for g in got)


def test_command(shop):
    run = CliRunner().invoke
    done = run(
        cli, ["make", str(shop / "good.kicad_pcb"), "--machine", "grbl", "--out", str(shop / "o")]
    )
    assert done.exit_code == 0, done.output
    assert "2 of 2 nets" in done.output
    assert "G-code/mill+2D+PCB" in done.output
    assert {p.suffix for p in (shop / "o").iterdir()} == {".png", ".nc", ".txt"}
    again = run(cli, ["make", str(shop / "good.kicad_pcb"), "--out", str(shop / "o")])
    assert again.exit_code == 2 and "not empty" in again.output
    tight = run(cli, ["make", str(shop / "tight.kicad_pcb"), "--out", str(shop / "t")])
    assert tight.exit_code == 1 and "stay joined: A, B" in tight.output
    fine = run(
        cli, ["make", str(shop / "tight.kicad_pcb"), "--tool", "v30/0.1", "--out", str(shop / "v")]
    )
    assert fine.exit_code == 0, fine.output
    assert "the copper may lie at most 0.06 mm lower" in fine.output
    rough = run(
        cli, ["make", str(shop / "good.kicad_pcb"), "--uneven", "0.1", "--out", str(shop / "r")]
    )
    assert rough.exit_code == 0 and "WARNING, not flat enough" in rough.output


def test_action(shop):
    async def board(source):
        return one_sided(0.3), None

    agent = SimpleNamespace(
        board=board, engine=Engine(shop), focus=lambda: "check",
        chat=SimpleNamespace(design_path="tight.kicad_pcb"),
    )  # fmt: skip
    done = asyncio.run(mill_board(agent, MillBoard()))
    assert "1 of 3 nets" in done.summary
    assert done.targets[0].tab == "x-make"
    assert "stay joined" in json.dumps(done.data)
    assert "the copper may lie at most" in json.dumps(done.data)
    rough = asyncio.run(mill_board(agent, MillBoard(uneven=0.1)))
    assert "less flat than the cut allows" in rough.summary
    with pytest.raises(ActionError, match="unknown machine"):
        asyncio.run(mill_board(agent, MillBoard(machine="x")))
    assert ACTIONS["mill_board"].free and not ACTIONS["mill_board"].job


def test_the_same_limits_hold_for_command_page_and_chat(shop):
    d = two_sided()
    d.board.thickness = 25
    write_kicad_pcb(d, shop / "thick.kicad_pcb")

    async def board(source):
        return d, None

    agent = SimpleNamespace(
        board=board, engine=Engine(shop), focus=lambda: "check",
        chat=SimpleNamespace(design_path="thick.kicad_pcb"),
    )  # fmt: skip
    run = lambda *more: CliRunner().invoke(
        cli,
        [
            "make",
            str(shop / "thick.kicad_pcb"),
            "--machine",
            "grbl",
            "--out",
            str(shop / "x"),
            *more,
        ],
    )
    for setup, words, says in (
        ({}, [], "0.4 to 3.2 mm"),
        ({"thickness": 60}, ["--thickness", "60"], "0.1 to 20 mm"),
        (
            {"thickness": 1.6, "spindle": 0},
            ["--thickness", "1.6", "--spindle", "0"],
            "1000 to 60000",
        ),
    ):
        told = run(*words)
        assert told.exit_code == 2 and says in told.output and "[type=" not in told.output
        assert not (shop / "x").exists()
        (got,) = ask(shop, order("thick.kicad_pcb", machine="grbl", **setup))
        assert 400 <= got.status_code < 500 and says in got.json()["detail"]
        if "spindle" not in setup:
            with pytest.raises(ActionError, match=says):
                asyncio.run(mill_board(agent, MillBoard(machine="grbl", **setup)))
    assert run("--thickness", "1.6").exit_code == 0
    done = asyncio.run(mill_board(agent, MillBoard(machine="grbl", thickness=1.6)))
    assert "4 of 4 nets" in done.summary
    short = CliRunner().invoke(
        cli, ["make", str(shop / "good.kicad_pcb"), "--cutter", "0.4", "--out", str(shop / "y")]
    )
    assert short.exit_code == 2 and "--cutter-length" in short.output
    fine = CliRunner().invoke(
        cli, ["make", str(shop / "good.kicad_pcb"), "--cutter", "0.4", "--cutter-length", "3",
              "--out", str(shop / "y")],
    )  # fmt: skip
    assert fine.exit_code == 0, fine.output
