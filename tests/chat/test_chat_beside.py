"""Messages while a check or a build runs."""

import asyncio

import pytest
from build_helpers import Author, candidate
from chat_helpers import Desk, actions, blocks, said, step
from engine_helpers import World

from freppy.chat.agent import Agent
from freppy.engine import Conflict
from freppy.features.source import Source
from freppy.models import ChatConfig, Usage
from freppy.review.worker import Reply

CHECK = ("check_design", {"design": "tiny"})
BUILD = ("build_board", {"description": "a blinky with one LED"})
ASKS = "How long still?"


class Running:
    """A chat whose check waits in its review until `end` is called."""

    def __init__(self, desk, *steps, **options):
        self.world = World()
        self.hold = self.world.worker.block["review"] = asyncio.Event()
        self.d = desk(step("I check it.", CHECK), *steps, world=self.world, **options)
        self.id = self.d.chats.create(ChatConfig(), design_path="tiny.kicad_sch").id

    async def start(self):
        self.d.chats.send(self.id, "check tiny")
        await self.until(lambda c: "review" in self.world.worker.calls)
        return self

    def send(self, text, **more):
        return self.d.chats.send(self.id, text, **more)

    async def until(self, true):
        return await self.d.settle(self.id, true)

    def end(self):
        self.hold.set()

    async def ended(self):
        return await self.d.chats.wait(self.id)

    @property
    def run(self):
        return self.d.engine.get(self.d.chats.get(self.id).run_ids[0])


def results(d):
    return [n for p in d.prompts for n in blocks(p) if n == "result of check"]


def order(chat):
    return [i.action.name if i.action else i.text.split("\n")[0] for i in chat.items]


async def test_the_job_ends_after_the_answer(desk):
    r = await Running(desk, step("It reviews now."), step("One fault.")).start()
    r.send(ASKS)
    chat = await r.until(lambda c: "It reviews now." in said(c))
    assert (chat.status, r.run.status) == ("working", "running")
    r.end()
    chat = await r.ended()
    assert order(chat) == ["check tiny", "I check it.", "check_design", ASKS,
                           "It reviews now.", "One fault."]  # fmt: skip
    assert len(results(r.d)) == 1 and len(chat.run_ids) == 1
    assert "you have answered it" in r.d.prompts[-1]


async def test_the_job_ends_during_the_answer(desk):
    r = Running(desk)

    async def late(call):
        r.end()
        await r.until(lambda c: r.d.engine.get(c.run_ids[0]).status == "failed")

    await r.start()
    r.d.steps += [step("It reviews now."), step("One fault.")]
    r.d.gate = asyncio.Event()
    r.send(ASKS)
    await asyncio.sleep(0.02)
    await late(None)
    await asyncio.sleep(0.02)
    assert said(r.d.chats.get(r.id)) == ["I check it."]
    r.d.gate.set()
    chat = await r.ended()
    assert order(chat)[-3:] == [ASKS, "It reviews now.", "One fault."]
    assert len(results(r.d)) == 1 and actions(chat)[0].status == "failed"


async def test_the_job_ends_just_as_the_message_arrives(desk, monkeypatch):
    r = Running(desk, step("It is over: one fault."))
    changed = Agent._job_changed

    def ask_first(agent, news):
        if not news:
            r.send(ASKS)
        changed(agent, news)

    monkeypatch.setattr(Agent, "_job_changed", ask_first)
    await r.start()
    r.end()
    chat = await r.ended()
    assert order(chat)[-2:] == [ASKS, "It is over: one fault."]
    assert len(results(r.d)) == 1 and "give the result too" in r.d.prompts[-1]


async def test_a_message_after_the_end_waits_for_the_result(desk):
    r = await Running(desk, step("One fault.")).start()
    r.d.gate = asyncio.Event()
    r.end()
    await r.until(lambda c: actions(c)[0].status == "failed")
    with pytest.raises(Conflict, match="working"):
        r.send(ASKS)
    r.d.gate.set()
    assert said(await r.ended())[-1].startswith("One fault.")


async def test_stop_during_the_answer_stops_the_job(desk):
    r = await Running(desk, step("Never said.")).start()
    r.d.gate = asyncio.Event()
    r.send(ASKS)
    await asyncio.sleep(0.02)
    chat = await r.d.chats.stop(r.id)
    assert (chat.status, actions(chat)[0].status, r.run.status) == ("idle", *["cancelled"] * 2)
    assert said(chat)[1:] == ["Stopped. The check was cancelled, so there is no result."]


async def test_a_new_server_goes_on_after_an_open_answer(desk, tmp_path):
    r = await Running(desk, step("Never said.")).start()
    r.d.gate = asyncio.Event()
    r.send(ASKS)
    await asyncio.sleep(0.02)
    await r.d.chats.shutdown()
    await r.d.engine.shutdown()
    fresh = Desk(tmp_path, [step("", CHECK), step("One fault.")])
    chat = fresh.chats.get(r.id)
    assert (chat.status, chat.items[-1].kind, actions(chat)[0].status) == ("idle", "error", "error")
    chat = await fresh.say("go on", chat)
    assert len(chat.run_ids) == 1 and len(results(fresh)) == 1
    assert said(chat)[-1].startswith("One fault.")


async def test_two_messages_in_quick_succession(desk):
    r = await Running(
        desk, step("It reviews now."), step("A resistor."), step("One fault.")
    ).start()
    r.send(ASKS)
    with pytest.raises(Conflict, match="still being answered"):
        r.send("what is R1?")
    await r.until(lambda c: "It reviews now." in said(c))
    await asyncio.sleep(0.02)
    r.send("what is R1?")
    await r.until(lambda c: "A resistor." in said(c))
    r.end()
    chat = await r.ended()
    assert order(chat)[3:] == [ASKS, "It reviews now.", "what is R1?", "A resistor.", "One fault."]
    assert len(results(r.d)) == 1


async def test_a_message_while_the_model_thinks_is_refused(desk):
    r = Running(desk)
    r.d.gate = asyncio.Event()
    r.send("check tiny")
    await asyncio.sleep(0.01)
    with pytest.raises(Conflict, match="working"):
        r.send(ASKS)
    await r.d.chats.stop(r.id)


async def test_the_model_reads_how_far_the_check_is(desk):
    r = await Running(desk, step("It reviews now."), step("One fault.")).start()
    r.send(ASKS)
    await r.until(lambda c: "It reviews now." in said(c))
    state = blocks(r.d.prompts[1])["state"]
    job = state["running_job"]
    assert (job["kind"], job["design"]) == ("check", "tiny.kicad_sch")
    assert "native" in job["stages_ended"] and "review" in job["stages_not_ended"]
    assert job["time_left"] == "not known" and "seconds_so_far" in job
    assert "outcome" not in state["last_check"] and "never a time" in r.d.prompts[1]
    r.end()
    await r.ended()
    assert "never a time" not in r.d.prompts[2]


async def test_the_model_reads_how_far_the_build_is(desk):
    author = Author(candidate("c1"), candidate("c2"))
    author.hang = asyncio.Event()
    d = desk(step("", BUILD), step("Two tried."), author=author)
    chat = d.chats.create()
    d.chats.send(chat.id, "build a blinky")
    async with asyncio.timeout(3):
        await author.hang.wait()
    d.chats.send(chat.id, ASKS)
    await d.settle(chat.id, lambda c: "Two tried." in said(c))
    state = blocks(d.prompts[1])["state"]
    assert {"layouts_tried", "layouts_legal", "layouts_asked_for"} <= state["running_job"].keys()
    assert state["last_build_of_this_chat"]["status"].startswith("still running")
    chat = await d.chats.stop(chat.id)
    assert len(chat.build_ids) == 1 and actions(chat)[0].status == "passed"


@pytest.mark.parametrize(
    "call",
    [CHECK, BUILD, ("relayout", {"smaller": True}), ("edit_layout", {"do": "undo"}),
     ("save_edited_layout", {}), ("swap_part", {"ref": "R1", "value": "1k", "make": True}),
     ("finish_board", {}), ("watch_design", {})],
)  # fmt: skip
async def test_what_would_collide_is_refused_by_code(desk, call):
    r = await Running(desk, step("", call), step("Not now."), step("One fault.")).start()
    r.send("do it")
    await r.until(lambda c: "Not now." in said(c))
    refused = blocks(r.d.prompts[2])[f"result of {call[0]}"]
    assert refused["ok"] is False
    assert "A check of tiny.kicad_sch is running (reviewing" in refused["error"]
    assert "stop" in refused["error"]
    r.end()
    chat = await r.ended()
    assert (len(chat.run_ids), chat.build_ids, len(actions(chat))) == (1, [], 1)


async def test_looking_is_allowed_and_leaves_the_board_of_the_job_active(desk, tmp_path):
    (tmp_path / "other.kicad_sch").write_text("(kicad_sch)")
    looks = [("find", {"kind": "part", "query": "R1"}), ("open_design", {"design": "other"})]
    r = await Running(desk, step("", *looks), step("Seen."), step("One fault.")).start()
    r.send("what is R1, and what is in other?")
    chat = await r.until(lambda c: "Seen." in said(c))
    assert [a.status for a in actions(chat)[1:]] == ["passed", "passed"]
    assert chat.items[-2].targets[0].design_path == "other.kicad_sch"
    assert chat.design_path == "tiny.kicad_sch"
    r.end()
    await r.ended()


async def test_design_and_settings_stay_while_a_job_runs(desk, tmp_path):
    (tmp_path / "other.kicad_sch").write_text("(kicad_sch)")
    r = await Running(desk, step("One fault.")).start()
    with pytest.raises(Conflict, match="A check of tiny.kicad_sch is running.*stop it"):
        r.d.chats.update(r.id, {"design_path": "other.kicad_sch"})
    with pytest.raises(Conflict, match="settings"):
        r.d.chats.update(r.id, {"config": ChatConfig(max_cost_usd=9)})
    same = {"title": "Mine", "design_path": "tiny.kicad_sch", "config": ChatConfig()}
    assert r.d.chats.update(r.id, same).title == "Mine"
    r.end()
    await r.ended()
    assert r.d.chats.update(r.id, {"config": ChatConfig(max_cost_usd=9)}).config.max_cost_usd == 9


async def test_pointing_at_another_board_does_not_move_the_job(desk, tmp_path):
    from freppy.chat.pointed import Pointed

    (tmp_path / "other.kicad_sch").write_text("(kicad_sch)")
    r = await Running(desk, step("A resistor."), step("One fault.")).start()
    r.send("what is this", about=Pointed(source=Source(design_path="other.kicad_sch"), refs=["R1"]))
    chat = await r.until(lambda c: "A resistor." in said(c))
    told = blocks(r.d.prompts[1])["state"]["user_points_at"]
    assert told["parts"][0]["ref"] == "R1" and "another board" in told["other_board"]
    assert chat.design_path == "tiny.kicad_sch"
    r.end()
    await r.ended()


async def test_a_question_cannot_stop_the_job(desk):
    r = Running(desk, step("", "stop_job"), step("It goes on."), step("One fault."))
    r.d.consent = lambda call: "ask to stop" not in call.prompt
    await r.start()
    r.send(ASKS)
    chat = await r.until(lambda c: "It goes on." in said(c))
    assert r.run.status == "running" and len(actions(chat)) == 1
    r.end()
    assert actions(await r.ended())[0].status == "failed"


async def test_a_wish_to_stop_in_the_chat_stops_it(desk):
    r = await Running(desk, step("", "stop_job"), step("It is stopped.")).start()
    r.send("stop it")
    chat = await r.ended()
    assert [a.status for a in actions(chat)] == ["cancelled", "passed"]
    assert said(chat)[-1] == "It is stopped."


async def test_a_question_back_does_not_swallow_the_result(desk):
    asks = step("", ask={"question": "Which one?", "options": []})
    find = step("", ("find", {"kind": "part", "query": "R1"}))
    r = await Running(desk, asks, find, step("One fault.")).start()
    r.send("what about it?")
    await r.until(lambda c: c.items[-1].kind == "ask")
    r.end()
    assert said(await r.ended())[-1].startswith("One fault.")


async def test_the_page_sees_one_end_for_each_answer(desk):
    find = ("find", {"kind": "part", "query": "R1"})
    quiet = step("", ("show", {"tab": "circuit"}), finished=True)
    r = await Running(
        desk, step("I look.", find), step("A resistor."), quiet, step("Over.")
    ).start()
    r.send("what is R1?")
    chat = await r.until(lambda c: len(said(c)) == 2)
    assert said(chat)[1] == "I look.\n\nA resistor."
    await asyncio.sleep(0.02)
    r.send("show it")
    chat = await r.until(lambda c: len(said(c)) == 3)
    assert said(chat)[2] == "Done."
    r.end()
    await r.ended()


async def ask_until_refused(r, most=6):
    for n in range(most):
        r.send(ASKS)
        chat = await r.until(lambda c, n=n: len(said(c)) == n + 2)
        if "budget is kept for what is running" in said(chat)[-1]:
            return n
        await asyncio.sleep(0.02)
    raise AssertionError("never refused")


async def test_questions_stop_before_the_money_of_the_job(desk):
    r = Running(desk, *[step("One.")] * 3, cost=0.1)
    r.d.chats.update(r.id, {"config": ChatConfig(max_cost_usd=2.0)})
    await r.start()
    before = r.d.chats.get(r.id).usage.cost_usd
    assert await ask_until_refused(r) == 2
    assert r.d.chats.get(r.id).usage.cost_usd - before == pytest.approx(0.2)
    assert r.run.status == "running"
    r.end()
    assert said(await r.ended())[-1].startswith("One.")


@pytest.mark.parametrize("limits", [{"max_calls": 32}, {"max_tokens": 3200}])
async def test_questions_stop_before_the_calls_and_tokens_of_the_job(desk, limits):
    r = Running(desk, *[step("One.")] * 9)
    r.d.chats.update(r.id, {"config": ChatConfig(**limits)})
    if "max_tokens" in limits:
        plain = r.d.model.run

        async def counted(*args, **more):
            reply = await plain(*args, **more)
            return Reply(reply.data, Usage(calls=1, input_tokens=100))

        r.d.model.run = counted
    await r.start()
    answers = await ask_until_refused(r)
    used, most = r.d.chats.get(r.id).usage, r.run.config
    assert answers == 3
    if "max_calls" in limits:
        assert used.calls - r.run.usage.calls + most.max_calls <= 32
    await r.d.chats.stop(r.id)


async def test_a_refused_build_is_not_announced_as_a_plan(desk, monkeypatch):
    monkeypatch.setattr("freppy.features.plan.chat.asks_first", lambda: True)
    r = await Running(desk, step("", BUILD), step("Not now."), step("One fault.")).start()
    r.send("build another")
    chat = await r.until(lambda c: "Not now." in said(c)[-1])
    assert said(chat)[1:] == ["Not now."]
    await r.d.chats.stop(r.id)


async def test_a_message_beside_a_job_is_told_that_lookups_work(desk):
    find = step("", ("find", {"kind": "part", "query": "R1"}))
    r = await Running(desk, find, step("A resistor.")).start()
    r.send("what is R1?")
    await r.until(lambda c: "A resistor." in said(c))
    first, second = r.d.prompts[1:3]
    assert "No action has been asked for since this message" in first
    assert "find, show and open_design work as always" in first
    assert "Go on from the results" not in first and "so far" not in first
    assert "No action has been asked for" not in second and "result of find" in blocks(second)
    await r.d.chats.stop(r.id)
