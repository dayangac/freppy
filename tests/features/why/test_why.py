from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from freppy.author.saved import read_plan
from freppy.author.symbols import symbol_dirs
from freppy.author.toolkit import Toolkit
from freppy.chat.actions import ActionError
from freppy.cli import app
from freppy.engine import Engine
from freppy.features.why import hunt
from freppy.features.why.actions import WhyFailed, why_failed
from freppy.features.why.builds import Bench, attempt
from freppy.features.why.desk import Desk
from freppy.features.why.model import Case, Cause, Offer, Report
from freppy.features.why.room import pitch_cause
from freppy.features.why.words import report_lines, step
from freppy.machine import get_machine, with_layers
from freppy.server.app import create_app
from tests.features.finish.finish_boards import needs_kicad
from tests.features.why.failing_boards import BOARDS, FAB, MILL, Bad, R, header

BY_NAME = {b.name: b for b in BOARDS}
pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")


def failed(bad: Bad):
    """The first layout of this board, as a build keeps it."""
    machine = get_machine(bad.machine)
    if bad.layers:
        machine = with_layers(machine, bad.layers)
    saved = read_plan(bad.plan(), machine)
    bench = Bench(saved, "plain", None, machine, None, [], placed=False)
    made = attempt(bench.anew("arrange", 0), Toolkit()).candidate
    assert not made.legal
    return machine, made


def diagnosed(tmp_path, name: str) -> list[Cause]:
    bad = BY_NAME[name]
    machine, made = failed(bad)
    case = Case(kind="build", root=str(tmp_path), design=made.design, machine=machine, plan=bad.plan(),
                note="plain", findings=made.findings, seconds=60)  # fmt: skip
    one = hunt.Hunt(case, lambda _: None, lambda *_: None)
    one._diagnose()
    return one.report.causes


@pytest.mark.parametrize("name", [
    "connector longer than the board", "one part too many, fab", "mounting hole in the way, fab",
    "mounting hole in the way, mill", "connector in the way, mill", "two nets that cross, mill",
    "wide track, fab", "wide track, mill", "pins closer than the tool, mill",
    "power tab in the way on one layer, fab", "narrow neck in the board, fab",
])  # fmt: skip
def test_the_named_cause_is_the_true_one(tmp_path, name):
    first = diagnosed(tmp_path, name)[0]
    assert first.kind in BY_NAME[name].truth
    assert all(ref in first.refs for ref in BY_NAME[name].names)


def test_the_spot_lies_in_the_gap_beside_the_hole(tmp_path):
    first = diagnosed(tmp_path, "mounting hole in the way, mill")[0]
    assert abs(first.x - 7.82) < 3.5
    assert "1.20 mm" in first.detail


def test_usual_pads_are_no_fault_of_the_machine():
    plan = read_plan(BY_NAME["too small, mill"].plan(), get_machine(MILL)).plan
    assert pitch_cause(plan, get_machine(MILL)) is None
    fine = read_plan(BY_NAME["pins closer than the tool, mill"].plan(), get_machine(MILL)).plan
    assert pitch_cause(fine, get_machine(FAB)) is None


def test_a_part_that_the_user_holds_moves_only_with_a_word_about_it():
    bad = BY_NAME["mounting hole in the way, mill"]
    machine, made = failed(bad)
    bench = Bench(read_plan(bad.plan(), machine), "plain", made.design, machine, None, ["H1"], placed=True)
    moves = list(bench.tries()["move"])
    assert moves
    for one in moves:
        assert ("H1" in one.refs) == bool(one.gives_up)
        assert not {"J1", "J2"} & set(one.refs)


def test_a_layout_that_is_kept_stays_in_place():
    bad = Bad("small", FAB, (30, 20), {"J1": header(2), "R1": R}, {"A": "J1.1 R1.1", "B": "J1.2 R1.2"},
              {}, ("room",))  # fmt: skip
    machine = get_machine(FAB)
    saved = read_plan(bad.plan(), machine)
    first = attempt(Bench(saved, "plain", None, machine, None, [], placed=False).anew("arrange", 0), Toolkit())
    design = first.candidate.design
    again = attempt(Bench(saved, "plain", design, machine, None, [], placed=True).pinned("again", {}), Toolkit())
    assert again.candidate.legal
    for old in design.parts:
        new = again.candidate.design.part(old.ref).placement
        assert (new.x, new.y) == pytest.approx((old.placement.x, old.placement.y), abs=0.01)
        assert new.rotation == old.placement.rotation


def test_words():
    assert step("H1", (2, 0, 0)) == "Move H1 2 mm right"
    assert step("H1", (0, -1.5, 270)) == "Move H1 1.5 mm up and turn it by 90\u00b0"
    lines = report_lines(Report(
        causes=[Cause(kind="hole", title="shut", x=1, y=2)], done=True,
        offers=[Offer(id="way-t1", way="larger", title="Make it larger", costs=["2 mm"], gives_up=["size"])],
    ))  # fmt: skip
    assert lines == ["shut (at 1.0, 2.0)", "1. works: Make it larger (2 mm). Gives up: size"]
    none = report_lines(Report(causes=[Cause(kind="hole", title="shut")], tried={"move": 3}, done=True))
    assert none[-1] == "None of 3 changes that were tried gave a board that passes"


def test_the_page_gets_plain_answers(tmp_path):
    with TestClient(create_app(Engine(tmp_path)), base_url="http://127.0.0.1") as client:
        assert client.post("/api/x/why", json={}).status_code == 400
        assert client.post("/api/x/why", json={"build_id": "nothing"}).status_code in (400, 404)
        assert client.get("/api/x/why/0123456789abcdef").status_code == 404
        assert client.get("/api/x/why/..%2f..%2fetc").status_code == 404


@needs_kicad
async def test_an_offer_becomes_a_version_that_kicad_accepts(tmp_path):
    engine = Engine(tmp_path)
    old = BY_NAME["connector longer than the board"].store(engine, "20260101-000000-aaaaaa")
    build = engine.builds.relayout(old)
    engine.builds.start(build.id)
    build = await engine.builds.wait(build.id)
    assert build.status == "failed"
    desk = Desk(engine)
    job = await desk.wait((await desk.start(build_id=build.id, seconds=60)).id)
    assert job.state == "done"
    offer = job.report.offers[0]
    assert offer.outline["width"] > 26
    assert offer.way == "larger" and offer.gives_up
    job = await desk.take(job.id, offer.id)
    made = await engine.builds.wait(job.builds[offer.id])
    assert (made.status, made.kicad, made.parent) == ("passed", "accepted", build.id)
    assert engine.builds.get(build.id) == build
    if "outline" in inspect.signature(engine.builds.adopt).parameters:
        assert made.config.outline.width == offer.outline["width"]
    assert (await desk.take(job.id, offer.id)).builds == job.builds


def test_growth_starts_with_leaps_and_then_goes_up_in_small_steps():
    bad = BY_NAME["one part too many, fab"]
    machine = get_machine(FAB)
    bench = Bench(read_plan(bad.plan(), machine), "plain", None, machine, None, [], placed=False)
    grown = [t.grown for t in bench.tries()["larger"]]
    assert grown[:4] == [8, 20, 40, 90]
    assert grown[4] == 2
    assert bench.now.width == 17.5


@needs_kicad
async def test_the_chat_takes_an_offer(tmp_path):
    engine = Engine(tmp_path)
    old = BY_NAME["connector longer than the board"].store(engine, "20260101-000000-aaaaaa")
    touched = {}
    agent = SimpleNamespace(
        engine=engine, focus=lambda: "build", need_build=lambda: engine.builds.get(old),
        chat=SimpleNamespace(build_ids=[old]), session=SimpleNamespace(touch=lambda **k: touched.update(k)),
    )  # fmt: skip
    said = await why_failed(agent, WhyFailed())
    assert "J1 does not fit" in said.summary and said.data["works"]
    made = await why_failed(agent, WhyFailed(take=1))
    assert made.data["kicad"] == "accepted"
    assert len(touched["build_ids"]) == 2
    with pytest.raises(ActionError):
        await why_failed(agent, WhyFailed(take=9))


@needs_kicad
def test_the_command_names_the_cause_and_the_offer(tmp_path):
    old = BY_NAME["connector longer than the board"].store(Engine(tmp_path), "20260101-000000-aaaaaa")
    got = CliRunner().invoke(app, ["why", f"build:{old}", "-w", str(tmp_path)])
    assert got.exit_code == 0, got.output
    assert "J1 does not fit on the board" in got.output and "1. works:" in got.output
    assert CliRunner().invoke(app, ["why", "build:nothing", "-w", str(tmp_path)]).exit_code == 2
