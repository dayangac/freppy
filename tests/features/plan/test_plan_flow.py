import asyncio
import json

import author_fakes
import httpx
import pytest
from chat_helpers import actions, said, step
from plan_helpers import TEXT, Planned, planned, supply
from typer.testing import CliRunner

from freppy import cli
from freppy.author import build
from freppy.author.circuit import with_supplies
from freppy.author.plan import Plan
from freppy.author.schemas import Supply
from freppy.engine import Engine
from freppy.features.plan import built, planner
from freppy.features.plan.edits import approved, build_text
from freppy.features.plan.store import Plans, PlanSettings, load_settings, save_settings
from freppy.models import Build, BuildConfig, RunStatus, Usage
from freppy.review import FakeWorker
from freppy.server import create_app

BUILD = ("build_board", {"description": TEXT})


def web(desk):
    app = create_app(desk.engine)
    app.state.chats = desk.chats
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
    )


def plan_of(desk, chat):
    return Plans(desk.engine.root).of_chat(chat.id)[-1]


async def test_a_build_request_ends_with_a_plan_and_no_build(desk):
    d = desk(step("Here is the plan.", BUILD))
    chat = await d.say("Build a splitter")
    assert (chat.status, chat.build_ids, d.author.calls) == ("waiting", [], [])
    plan = plan_of(d, chat)
    assert (plan.status, plan.chat_id) == ("open", chat.id)
    done = actions(chat)[-1]
    assert (done.status, done.args["plan"]) == (RunStatus.passed, plan.id)
    # The first step was paid once, and the chat counts it.
    assert chat.usage.cost_usd == pytest.approx(0.03)


@pytest.mark.parametrize("ask", [True, False])
async def test_the_chat_does_not_announce_a_build_while_it_makes_a_plan(desk, ask):
    save_settings(PlanSettings(ask=ask))
    d = desk(step("Starting the build from your description.", BUILD), step("Done."))
    first = said(await d.say("Build a splitter"))[0]
    plan = "Making a plan first. Nothing is built until you press Build this."
    assert first == (plan if ask else "Starting the build from your description.")


@pytest.mark.parametrize("blocks", [[], ["buck-5v"]])
async def test_a_board_with_ready_blocks_is_never_said_to_be_only_planned(desk, blocks):
    save_settings(PlanSettings(ask=False))
    again = ("build_again", {"change": "make it red"})
    d = desk(step("", BUILD), step("Done."), step("Working on it.", again), step("Red."))
    chat = await d.say("Build a splitter")
    save_settings(PlanSettings(ask=True))
    store = d.chats._store(chat.id)
    state = store.load_state()
    state.plans[chat.build_ids[0]].blocks = blocks
    store.save_state(state)
    chat = await d.say("Make it red", chat)
    assert len(chat.build_ids) == (2 if blocks else 1)
    promised = any("Nothing is built until" in text for text in said(chat))
    assert promised is not bool(blocks)
    if blocks:
        assert any("Building now" in text for text in said(chat))
        assert d.engine.builds.get(chat.build_ids[-1]).config.blocks == blocks


@pytest.mark.parametrize(
    ("usd", "same", "note"), [(0.32, True, "Within the limit"), (0.8, False, "Above the limit")]
)
def test_cost_is_compared_with_the_limit(usd, same, note):
    plan = planned()
    plan.estimate.limit_usd = 0.75
    row = built._cost(plan, Build(id="b", spec="x", created=0, config=BuildConfig(), usage=Usage(cost_usd=usd)))
    assert (row.same, row.note) == (same, note)


def test_a_typed_current_also_raises_the_ground_it_returns_by():
    nets = {"+12V": [("J1", "1"), ("U1", "1")], "GND": [("J1", "2"), ("U1", "2")]}
    circuit = Plan(title="x", parts=[], nets=nets, currents={"+12V": 3, "GND": 3})
    raised, lost = with_supplies(circuit, [Supply(refs=["J1"], volts=12, amps=5)])
    assert (raised.currents, lost) == ({"+12V": 5, "GND": 5}, [])


async def test_the_button_builds_the_changed_plan_without_asking_the_model_again(desk):
    d = desk(step("", BUILD), step("The board is ready."))
    chat = await d.say("Build a splitter")
    plan = plan_of(d, chat)
    async with web(d) as http:
        changed = await http.post(f"/api/x/plan/{plan.id}/edits", json={"edits": [
            {"line": "supply", "id": "s1", "amps": 5}, {"line": "limit", "usd": 0.4}]})  # fmt: skip
        assert changed.status_code == 200, changed.text
        assert "spec" not in changed.json()["plan"] or changed.json()["plan"]["spec"] == {}
        consents = len(d.consents)
        assert (await http.post(f"/api/x/plan/{plan.id}/build")).status_code == 200
        chat = await d.settle(chat.id)
        assert [i.text for i in chat.items if i.kind == "user"][-1] == "Build this"
        assert [a.name for a in actions(chat)] == ["build_board", "build_plan"]
        assert len(d.consents) == consents
        assert len(d.author.worker.calls) == 1
        assert d.author.approved[0]["supplies"][0]["amps"] == 5
        assert "12 V, 5 A" in d.author.calls[0][0]
        done = d.engine.builds.get(chat.build_ids[0])
        assert done.config.max_cost_usd == 0.4
        seen = (await http.get(f"/api/x/plan/{plan.id}")).json()
        assert seen["plan"]["build_id"] == done.id and seen["built"]["finished"]
        again = await http.post(f"/api/x/plan/{plan.id}/edits", json={"edits": []})
        assert again.status_code == 409


async def test_a_typed_yes_needs_the_consent_check(desk):
    d = desk(step("", BUILD), step("", "build_plan"), step("No."), consent=lambda c: "build_plan" not in c.prompt)  # fmt: skip
    chat = await d.say("Build a splitter")
    chat = await d.say("What does it do?", chat)
    assert chat.build_ids == [] and plan_of(d, chat).status == "open"


async def test_a_typed_yes_builds(desk):
    d = desk(step("", BUILD), step("", "build_plan"), step("Done."))
    chat = await d.say("Build a splitter")
    chat = await d.say("yes, go", chat)
    assert len(chat.build_ids) == 1 and plan_of(d, chat).build_id == chat.build_ids[0]


async def test_a_plan_put_aside_is_not_built(desk):
    d = desk(step("", BUILD), step("", "build_plan"), step("It is put aside."))
    chat = await d.say("Build a splitter")
    async with web(d) as http:
        assert (await http.post(f"/api/x/plan/{plan_of(d, chat).id}/decline")).status_code == 200
    chat = await d.say("and now?", chat)
    assert chat.build_ids == []


async def test_the_model_cannot_approve_by_naming_another_plan(desk):
    d = desk(step("", BUILD), step("", ("build_plan", {"plan": "20200101-000000-abcdef"})), step("."))
    chat = await d.say("Build a splitter")
    chat = await d.say("go", chat)
    assert chat.build_ids == []


async def test_people_in_a_hurry_can_build_without_asking(desk):
    assert load_settings().ask
    save_settings(PlanSettings(ask=False))
    d = desk(step("", BUILD), step("Done."))
    chat = await d.say("Build a splitter")
    assert len(chat.build_ids) == 1 and d.author.approved == [None]


async def test_a_plan_that_fails_is_paid_and_told(desk):
    d = desk(step("", BUILD), step("That did not work."), author=Planned(first={"bad": 1}))
    chat = await d.say("Build a splitter")
    assert said(chat)[-1] == "That did not work."
    assert actions(chat)[-1].status == RunStatus.error
    assert chat.usage.cost_usd == pytest.approx(0.06)


async def test_bad_edits_are_refused_and_change_nothing(desk):
    d = desk(step("", BUILD))
    chat = await d.say("Build a splitter")
    plan = plan_of(d, chat)
    async with web(d) as http:
        for bad in ({"line": "supply", "id": "nope", "amps": 1}, {"line": "supply", "id": "s1", "amps": -1},
                    {"line": "board", "width": 10}, {"line": "board", "layers": 4}, {"line": "x"}):  # fmt: skip
            found = await http.post(f"/api/x/plan/{plan.id}/edits", json={"edits": [bad]})
            assert found.status_code in (400, 422), (bad, found.text)
        assert (await http.get("/api/x/plan/..%2f..%2fx")).status_code == 404
    assert plan_of(d, chat) == plan


async def test_the_author_takes_the_approved_step_and_keeps_the_current():
    plan = await asyncio.to_thread(planned, author_fakes.SPEC_TEXT)
    given = approved(plan) | {
        "spec": author_fakes.SPEC | {"questions": []},
        "supplies": [{"name": "Input", "refs": ["J1"], "volts": 5, "amps": 3}],
    }
    worker, seen = FakeWorker(author_fakes.placed_replies()), []
    found = await build(author_fakes.SPEC_TEXT, author_fakes.MACHINE, worker, jobs=0,
                        toolkit=author_fakes.toolkit(), approved=given, on_plan=seen.append)  # fmt: skip
    assert found[0].design is not None
    assert "author.spec" not in [c.label for c in worker.calls]
    assert max(json.loads(json.dumps(seen[0]))["plan"]["currents"].values()) == 3


async def test_copper_that_no_rule_could_judge_is_not_called_good(monkeypatch):
    plan = await asyncio.to_thread(
        planned, author_fakes.SPEC_TEXT, supplies=[supply(volts=5, amps=3)]
    )
    given = {"spec": author_fakes.SPEC, "supplies": approved(plan)["supplies"]}
    seen = []
    found = await build(author_fakes.SPEC_TEXT, author_fakes.MACHINE,
                        FakeWorker(author_fakes.replies()), jobs=0, toolkit=author_fakes.toolkit(),
                        approved=given, on_plan=seen.append)  # fmt: skip
    monkeypatch.setattr(built, "Toolkit", author_fakes.toolkit)
    monkeypatch.setattr(built, "thin_copper", lambda *_: [])

    def row():
        return built._copper(plan, found[0].design, seen[-1], author_fakes.MACHINE)[0]

    assert (row().same, row().built) == (True, "copper carries 3 A")
    monkeypatch.setattr("freppy.author.ampacity.heavy_pins", lambda *_: [("J1", "1")])
    monkeypatch.setattr(built, "heavy_pins", lambda *_: [("J1", "1")], raising=False)
    assert (row().same, row().note) == (False, "not checked")


def test_the_command_line_writes_a_plan_that_a_build_takes(tmp_path, monkeypatch):
    author = Planned()
    monkeypatch.setattr(planner, "Toolkit", author_fakes.toolkit)
    modules = author.modules()
    modules._overrides["make_worker"] = lambda config: author.worker
    monkeypatch.setattr(cli, "make_engine", lambda root: Engine(tmp_path, modules))
    out, run = tmp_path / "plan.json", CliRunner().invoke
    first = run(cli.app, ["plan", TEXT, "--out", str(out), "-w", str(tmp_path)])
    assert first.exit_code == 0, first.output
    assert "3 A (you said)" in first.output and author.calls == []
    second = run(cli.app, ["build", "--plan", str(out), "-w", str(tmp_path), "--json"])
    assert second.exit_code == 0, second.output
    assert author.approved[0]["spec"]["title"] == "Splitter"
    assert run(cli.app, ["build", "-w", str(tmp_path)]).exit_code == 2
    out.write_text("{}")
    broken = run(cli.app, ["build", "--plan", str(out), "-w", str(tmp_path)])
    assert broken.exit_code == 2 and "is not a plan" in broken.output


def test_an_approved_plan_survives_a_restart(tmp_path):
    plan, author = planned(supplies=[supply(amps=2, quote="")]), Planned()
    engine = Engine(tmp_path, author.modules())
    made = engine.builds.create(build_text(plan), BuildConfig(), approved=approved(plan))
    fresh = Engine(tmp_path, author.modules())
    assert fresh.builds._store(made.id).load_approved() == approved(plan)
