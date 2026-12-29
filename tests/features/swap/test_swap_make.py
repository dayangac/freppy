from __future__ import annotations

import json
import shutil

import httpx
import pytest
from typer.testing import CliRunner

from freppy.author.saved import read_plan
from freppy.author.symbols import symbol_dirs
from freppy.author.toolkit import netlist_design
from freppy.chat.actions import ActionError
from freppy.cli import app
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.export import write_kicad_pcb
from freppy.features.edit.context import Context
from freppy.features.edit.session import Session
from freppy.features.edit.state import State
from freppy.features.source import Source
from freppy.features.swap.actions import SwapPart, swap_part
from freppy.features.swap.compare import Swap
from freppy.features.swap.make import _labelled, forget, plan_with, put, same_pads
from freppy.features.swap.model import Ask
from freppy.features.swap.service import Service
from freppy.machine import get_machine
from freppy.server.app import create_app
from tests.features.finish.finish_builds import BUILD, built
from tests.features.swap.boards import C8, R6, SOT223, plan_for, routed, supply

needs_kicad = pytest.mark.skipif(
    not shutil.which("kicad-cli") and not symbol_dirs(), reason="KiCad is not installed"
)
pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")
MACHINE = get_machine("jlcpcb-2layer")
HERE = {"design_path": "demo.kicad_pcb"}


@pytest.fixture(scope="module")
def board():
    return routed(supply())


def placed_by(board, plan=None, **more):
    swap = Swap(board, {}, Ask(**more))
    ctx = Context(MACHINE, "design")
    keep = bool(same_pads(swap))
    return swap, keep, put(Session(board, ctx), ctx, swap, False, keep)


def nets_on(design, ref):
    return {p.number: p.net for p in design.board.pads if p.ref == ref}


def test_the_same_pads_keep_every_track(board):
    _, keep, tried = placed_by(board, ref="R1", value="1k 1%")
    made = tried.done.state.design
    assert keep and tried.verdict.finished
    assert made.board.tracks == board.board.tracks and made.board.vias == board.board.vias
    assert made.part("R1").value == "1k 1%"


def test_another_footprint_is_laid_again_and_judged(board):
    _, keep, tried = placed_by(board, ref="R1", value="1k", footprint=R6)
    made = tried.done.state.design
    assert not keep and tried.verdict.finished, tried.faults
    assert made.part("R1").footprint == R6
    assert nets_on(made, "R1") == nets_on(board, "R1")
    assert {p.width for p in made.board.pads if p.ref == "R1"} != {
        p.width for p in board.board.pads if p.ref == "R1"
    }


def test_another_pin_order_moves_the_tracks(board):
    _, keep, tried = placed_by(
        board, ref="U1", value="LDO33", pins="1 VI, 2 GND, 3 VO", footprint=SOT223
    )
    made = tried.done.state.design
    assert not keep
    assert nets_on(made, "U1") == {"1": "+5V", "2": "GND", "3": "+3V3"}
    nodes = {n.name: {x.pin for x in n.nodes if x.ref == "U1"} for n in made.nets}
    assert (nodes["+5V"], nodes["GND"], nodes["+3V3"]) == ({"1"}, {"2"}, {"3"})
    if not tried.faults:
        assert tried.verdict.finished


def test_no_room_is_said_and_never_called_finished(board):
    _, _, tried = placed_by(
        board, ref="C2", value="100nF 50V", footprint="Capacitor_THT:CP_Radial_D16.0mm_P7.50mm"
    )
    assert tried.faults and not tried.verdict.finished
    assert any("overlap" in t for t in tried.faults)


def test_the_saved_circuit_holds_the_new_part(board):
    plan = plan_for(board)
    swap = Swap(board, {}, Ask(ref="U1", value="LDO33", pins="1 VI, 2 GND, 3 VO", footprint=SOT223))
    ctx = Context(MACHINE, "build", plan)
    new = plan_with(plan, swap, ctx)
    u1 = netlist_design(new).part("U1")
    assert (u1.value, {p.number: p.net for p in u1.pins}) == (
        "LDO33",
        {"1": "+5V", "2": "GND", "3": "+3V3"},
    )
    assert plan.part("U1").value == "AMS1117-3.3" and ("U1", "1") in plan.nets["GND"]


FOOT = '(kicad_pcb (footprint "a" {} (property "Value" "1k") (property "MPN" "OLD-1") (property "Purpose" "lamp")) (footprint "a" (property "Reference" "R2") (property "MPN" "KEEP")))'


@pytest.mark.parametrize("named", ['(property "Reference" "R1")', '(fp_text reference "R1")'])
def test_old_order_codes_do_not_stay_in_the_copy(tmp_path, named):
    path = tmp_path / "x.kicad_pcb"
    path.write_text(FOOT.format(named))
    assert forget(path, "R1") == ["MPN"]
    text = path.read_text()
    assert "OLD-1" not in text and "KEEP" in text and "lamp" in text


# Through the doors


@pytest.fixture
def engine(tmp_path, monkeypatch, board):
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    root = tmp_path / "ws"
    root.mkdir()
    write_kicad_pcb(board, root / "demo.kicad_pcb", MACHINE)
    return Engine(root)


def ask(engine, *calls):
    async def go():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return [await client.request(m, f"/api/x/swap{u}", **more) for m, u, more in calls]

    import asyncio

    return asyncio.run(go())


def body(anyway=None, **more):
    return {"json": {"source": HERE, "ask": more} | ({} if anyway is None else {"anyway": anyway})}


def test_page(engine):
    parts, hits, good, bad, wrong, odd = ask(
        engine,
        ("GET", "/parts", {"params": HERE}),
        ("GET", "/search", {"params": {"q": "AMS1117-3.3"}}),
        ("POST", "/compare", body(ref="R1", value="1k 1%")),
        ("POST", "/compare", body(ref="R1", value="10k")),
        ("POST", "/make", body(ref="R1", value="10k", anyway=True)),
        ("POST", "/compare", body(ref="R1", value="1k", facts="it fits")),
    )
    assert parts.json()["has_board"] and {"U1", "R1"} <= {p["ref"] for p in parts.json()["parts"]}
    assert any(h["source"] == "Regulator_Linear:AMS1117-3.3" for h in hits.json())
    assert (good.json()["state"], bad.json()["state"]) == ("yes", "no")
    assert wrong.status_code == 400 and "Does not fit" in wrong.json()["detail"]
    assert odd.status_code == 400
    assert not list(engine.root.glob("*edited*"))


@needs_kicad
def test_a_copy_is_saved_and_the_original_stays(engine):
    source = engine.root / "demo.kicad_pcb"
    before = source.read_bytes()
    made, refused = ask(
        engine,
        ("POST", "/make", body(ref="R1", value="1k 1%", footprint=R6)),
        ("POST", "/make", body(ref="C2", value="100nF")),
    )
    assert made.status_code == 200, made.text
    got = made.json()
    assert got["finished"] and got["kicad_new"] == [] and got["tracks"] == "laid again"
    copy = engine.modules.load(engine.root / got["path"])
    assert (copy.part("R1").value, copy.part("R1").footprint) == ("1k 1%", R6)
    assert nets_on(copy, "R1") == nets_on(engine.modules.load(source), "R1")
    assert source.read_bytes() == before
    assert refused.status_code == 400


@needs_kicad
async def test_a_version_of_a_build_holds_the_new_part_in_its_circuit(tmp_path, monkeypatch, board):
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    engine = built(tmp_path, board, plan=plan_for(board))
    before = {
        p: p.read_bytes() for p in (engine.builds.dir / BUILD["build_id"]).rglob("*") if p.is_file()
    }
    want = Ask(ref="R1", value="1k 1%", footprint=R6)
    made = await Service(engine).make(Source(**BUILD), want)
    done = await engine.builds.wait(made.build_id)
    assert (done.status, done.kicad, done.parent) == ("passed", "accepted", BUILD["build_id"])
    store = engine.builds._store(made.build_id)
    plan = read_plan(store.load_plan(), MACHINE).plan
    assert (plan.part("R1").value, plan.part("R1").source) == ("1k 1%", R6)
    assert all(p.read_bytes() == raw for p, raw in before.items())
    with pytest.raises(ValueError, match="no room"):
        big = "Capacitor_THT:CP_Radial_D16.0mm_P7.50mm"
        await Service(engine).make(
            Source(**BUILD), Ask(ref="C2", value="100nF 50V", footprint=big), True
        )


def test_a_new_connector_gets_the_names_of_its_pins(board):
    ctx = Context(MACHINE, "fab", plan_for(board))
    state = _labelled(State(board, {}), ctx, "J1")
    names = {m.text for m in state.design.part("J1").marks}
    assert names and names <= {n.name for n in board.nets}
    assert all(not p.marks for p in state.design.parts if p.ref != "J1")


async def test_what_cannot_be_known_needs_a_word(engine):
    service, source = Service(engine), Source(**HERE)
    want = Ask(ref="C2", value="100nF 4V")
    with pytest.raises(ValueError, match="anyway"):
        await service.make(source, want)
    assert (await service.make(source, want, True)).path


def test_command(engine, monkeypatch):
    monkeypatch.setattr("freppy.cli.make_engine", lambda *a, **k: engine)
    run = lambda *a: CliRunner().invoke(app, ["swap", "demo.kicad_pcb", *a])
    assert "U1  AMS1117-3.3" in run().output
    good = run("R1", "--value", "1k 1%")
    assert (
        good.exit_code == 0 and "No fault found." in good.output and "Not compared" in good.output
    )
    assert run("R1", "--value", "10k").exit_code == 1
    assert run("R1").exit_code == 2 and run("R9", "--value", "1k").exit_code == 2
    assert run("C2", "--value", "100nF", "--footprint", C8).exit_code == 2
    assert json.loads(run("R1", "--value", "1k 1%", "--json").output)["state"] == "yes"
    assert "AMS1117-3.3" in run("--find", "AMS1117-3.3").output


class Agent:
    def __init__(self, engine):
        self.engine = engine

    def focus(self):
        return "check"

    def active_design(self):
        return "demo.kicad_pcb"


async def test_chat(engine):
    agent = Agent(engine)
    good = await swap_part(agent, SwapPart(ref="R1", value="1k 1%"))
    assert "no fault found" in good.summary and "Not compared" in good.summary
    assert good.targets[0].tab == "x-swap"
    assert (await swap_part(agent, SwapPart(ref="R1", value="10k"))).data[
        "answer"
    ] == "Does not fit"
    assert (await swap_part(agent, SwapPart(ref="R1", find="LM358"))).data
    with pytest.raises(ActionError, match="Does not fit"):
        await swap_part(agent, SwapPart(ref="R1", value="10k", make=True, anyway=True))


def test_a_schematic_alone_cannot_be_made(tmp_path):
    (tmp_path / "demo.kicad_sch").write_text("(kicad_sch)")
    bare = supply().model_copy(update={"board": None})
    engine = Engine(tmp_path, modules=Modules(load=lambda path: bare))
    got = ask(
        engine,
        (
            "POST",
            "/make",
            {
                "json": {
                    "source": {"design_path": "demo.kicad_sch"},
                    "ask": {"ref": "R1", "value": "1k 1%"},
                }
            },
        ),
    )[0]
    assert got.status_code == 400 and "no board" in got.json()["detail"]
