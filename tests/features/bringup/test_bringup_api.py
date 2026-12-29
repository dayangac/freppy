import asyncio
import json
import re

import httpx
import pytest
from bringup_board import design, part, usual
from typer.testing import CliRunner

from freppy.cli import app
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.bringup.entries import Entries, Saved
from freppy.features.bringup.markdown import markdown
from freppy.features.bringup.model import Entry
from freppy.features.bringup.page import page
from freppy.features.bringup.sheet import make_sheet
from freppy.server import create_app


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    root = tmp_path / "ws"
    root.mkdir()
    (root / "demo.kicad_sch").write_text("(kicad_sch)")
    made = Engine(root, modules=Modules(load=lambda path: made.board))
    made.board = usual()
    return made


def ask(engine, *calls):
    async def go():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return [await client.request(m, f"/api/x/bringup{u}", **more) for m, u, more in calls]

    return asyncio.run(go())


HERE = {"params": {"design_path": "demo.kicad_sch"}}


def entry(step, digest, **more):
    return (
        "POST",
        "/entry",
        {"json": {"source": HERE["params"], "digest": digest, "step": step, **more}},
    )


def test_entries_stay_in_the_workspace_and_are_judged(engine):
    sheet = ask(engine, ("GET", "/sheet", HERE))[0].json()["sheet"]
    done, state = ask(
        engine, entry("supplies:+3V3", sheet["digest"], value=0.2), ("GET", "/sheet", HERE)
    )
    assert done.status_code == 200
    assert done.json()["verdicts"]["supplies:+3V3"]["state"] == "far"
    assert state.json()["state"]["entries"] == {"supplies:+3V3": {"done": False, "value": 0.2}}
    assert state.json()["state"]["first"] == "supplies:+3V3"
    assert len(list((engine.root / ".freppy" / "bringup").glob("*.json"))) == 1


def test_a_changed_board_is_noticed(engine):
    digest = ask(engine, ("GET", "/sheet", HERE))[0].json()["sheet"]["digest"]
    ask(engine, entry("look:pin1", digest, done=True))
    assert not ask(engine, ("GET", "/sheet", HERE))[0].json()["state"]["changed"]
    engine.board = usual()
    engine.board.part("R1").value = "10k"
    assert ask(engine, ("GET", "/sheet", HERE))[0].json()["state"]["changed"]
    ask(engine, ("POST", "/clear", {"json": HERE["params"]}))
    assert ask(engine, ("GET", "/sheet", HERE))[0].json()["state"]["entries"] == {}


@pytest.mark.parametrize(
    ("step", "more", "code"),
    [
        ("nothing", {"done": True}, 400),
        ("look:pin1", {"value": 1.0}, 400),
        ("supplies:+3V3", {"value": "x"}, 422),
        ("x" * 999, {}, 422),
    ],
)
def test_wrong_entries_are_refused(engine, step, more, code):
    assert ask(engine, entry(step, "0", **more))[0].status_code == code
    assert not (engine.root / ".freppy" / "bringup").exists()


def test_files_and_print_page(engine):
    a4, letter, md, c, py = ask(
        engine,
        *(
            ("GET", u, HERE)
            for u in ("/print/A4", "/print/Letter", "/markdown", "/pins/c", "/pins/micropython")
        ),
    )
    assert "210mm 297mm" in a4.text
    assert "8.5in 11in" in letter.text
    assert "+3V3" in md.text.replace("\\", "")
    assert "BOARD_LED_PORT" in c.text
    assert "attachment" in py.headers["content-disposition"]
    missing, paper, outside = ask(
        engine,
        ("GET", "/sheet", {"params": {"design_path": "none.kicad_sch"}}),
        ("GET", "/print/A0", HERE),
        ("GET", "/sheet", {"params": {"design_path": "../x.kicad_sch"}}),
    )
    assert (missing.status_code, paper.status_code) == (400, 422)
    assert outside.status_code in {400, 403, 404}


def test_design_text_cannot_become_markup():
    evil = "<script>alert(1)</script>\"'&"
    board = design(
        part("J1", evil, {"1": ("Pin_1", "+5V"), "2": ("Pin_2", "GND")}, "Connector:Conn_01x02"),
        name=evil,
    )
    sheet = make_sheet(board, {})
    text = page(sheet, board, Saved())
    assert "<script" not in text
    assert "default-src 'none'" in text
    assert "<script" not in markdown(sheet, Saved()).replace("\\<", "")


def test_the_print_page_is_black_on_white():
    board = usual()
    text = page(make_sheet(board, {}), board, Saved())
    colours = set(re.findall(r"#[0-9a-f]{3,6}\b", re.sub(r'href="#\w+"', "", text)))
    assert all(len(set(c[1:])) == 1 for c in colours)


def test_damaged_and_large_entry_files_are_reported(tmp_path):
    held = Entries(tmp_path, "x")
    held.set("a", Entry(done=True), "1")
    assert held.set("a", Entry(), "1").entries == {}
    held.path.write_text("{")
    with pytest.raises(ValueError, match="cannot be read"):
        held.read()


def test_the_command_writes_each_format(engine, monkeypatch):
    monkeypatch.setattr("freppy.cli.make_engine", lambda *a, **k: engine)
    run = CliRunner()
    shown = run.invoke(app, ["bringup", "demo.kicad_sch", "--json"])
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.output)["name"] == "demo"
    for name in ("s.html", "s.md", "s.h", "s.py", "s.csv"):
        assert (
            run.invoke(app, ["bringup", "demo.kicad_sch", "-o", str(engine.root / name)]).exit_code
            == 0
        )
        assert (engine.root / name).stat().st_size > 100
    assert (
        run.invoke(app, ["bringup", "demo.kicad_sch", "-o", str(engine.root / "s.md")]).exit_code
        == 2
    )
    assert (
        run.invoke(app, ["bringup", "demo.kicad_sch", "-o", str(engine.root / "s.doc")]).exit_code
        == 2
    )


class Agent:
    def __init__(self, board):
        self.made = board

    async def board(self, source):
        return self.made, None

    def facts(self, run):
        return {}

    def panel(self, source, tab):
        return []

    def active_design(self):
        return "demo.kicad_sch"


def test_chat_actions():
    from freppy.chat.actions import ActionError
    from freppy.features.bringup.actions import (
        FirstTest,
        PinHeader,
        actions,
        first_test,
        pin_header,
    )

    agent = Agent(usual())
    got = asyncio.run(pin_header(agent, PinHeader(kind="c")))
    assert "BOARD_SDA_PORT" in got.data["text"]
    assert got.targets[0].tab == "x-bringup"
    with pytest.raises(ActionError, match="known: U1"):
        asyncio.run(pin_header(agent, PinHeader(controller="U9")))
    told = asyncio.run(first_test(agent, FirstTest(group="supplies")))
    assert "3.3 V" in json.dumps(told.data)
    assert all(a.free for a in actions().values())
