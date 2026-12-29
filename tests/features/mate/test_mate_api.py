import asyncio
import json

import httpx
import pytest
from mate_board import qwiic
from typer.testing import CliRunner

from freppy.cli import app
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.server import create_app

HERE = {"design_path": "demo.kicad_sch"}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    root = tmp_path / "ws"
    root.mkdir()
    (root / "demo.kicad_sch").write_text("(kicad_sch)")
    return Engine(root, modules=Modules(load=lambda path: qwiic(["GND", "+3V3", "SDA", "SCL"])))


def ask(engine, *calls):
    async def go():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return [await client.request(m, f"/api/x/mate{u}", **more) for m, u, more in calls]

    return asyncio.run(go())


def test_overview_and_answer(engine):
    seen, fits, own = ask(
        engine,
        ("GET", "/plugs", {"params": HERE}),
        ("POST", "/fit", {"json": {"source": HERE, "ref": "J3", "thing": "qwiic", "variant": "qwiic"}}),
        ("POST", "/fit", {"json": {"source": HERE, "ref": "J3", "pins": "VCC 3.3V, GND, SDA, SCL"}}),
    )  # fmt: skip
    assert [p["ref"] for p in seen.json()["plugs"]] == ["J3"]
    assert seen.json()["plugs"][0]["likely"] == ["qwiic"]
    assert len(seen.json()["things"]) == 12
    assert (fits.json()["state"], own.json()["state"]) == ("yes", "no")


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"ref": "J9", "thing": "qwiic"}, 400), ({"ref": "J3"}, 400), ({"ref": "J3", "thing": "x"}, 400),
        ({"ref": "J3", "thing": "qwiic", "pins": "GND, VCC"}, 400), ({"ref": "J3", "pins": "x" * 3000}, 422),
        ({"ref": "J3", "thing": "pi", "side": "left"}, 422),
    ],
)  # fmt: skip
def test_wrong_requests(engine, body, code):
    got = ask(engine, ("POST", "/fit", {"json": {"source": HERE, **body}}))[0]
    assert got.status_code == code


def test_command(engine, monkeypatch):
    monkeypatch.setattr("freppy.cli.make_engine", lambda *a, **k: engine)
    run = lambda *a: CliRunner().invoke(app, ["mate", "demo.kicad_sch", *a])
    assert "J3" in run().output
    assert "qwiic" in run("J3").output
    good = run("J3", "qwiic", "--variant", "qwiic")
    assert (good.exit_code, "no fault found" in good.output) == (0, True)
    assert "Not compared: height" in good.output and "fits" not in good.output
    assert run("J3", "--pins", "VCC 3.3V, GND, SDA, SCL").exit_code == 1
    assert run("J9", "qwiic").exit_code == 2
    assert run("J3", "qwiic", "--side", "left").exit_code == 2
    out = run("J3", "qwiic", "--variant", "qwiic", "--json").output
    assert json.loads(out)["state"] == "yes"


class Agent:
    def __init__(self, made):
        self.made = made

    async def board(self, source):
        return self.made, None

    def facts(self, run):
        return {}

    def panel(self, source, tab):
        return []

    def active_design(self):
        return "demo.kicad_sch"


def test_chat_action():
    from freppy.chat.actions import ActionError
    from freppy.features.mate.actions import DoesItFit, actions
    from freppy.features.mate.things import BY_ID

    action, agent = actions()["does_it_fit"], Agent(qwiic(["GND", "+3V3", "SDA", "SCL"]))
    assert action.free
    known = DoesItFit.model_json_schema()["properties"]["thing"]
    assert set(known["anyOf"][0]["enum"]) == set(BY_ID)

    def say(**more):
        return asyncio.run(action.run(agent, DoesItFit(**more)))

    assert say().data["connectors"][0]["ref"] == "J3"
    found = say(connector="J3", thing="qwiic")
    assert found.targets[0].tab == "x-mate"
    # 3.3 V is right for both kinds, so nobody has to be asked.
    assert found.data["answer"] == "no fault found"
    assert "Not compared" in found.summary and "fits" not in found.summary
    with pytest.raises(ActionError):
        say(connector="J9", thing="qwiic")
