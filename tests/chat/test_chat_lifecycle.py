import asyncio
import json

import pytest
from build_helpers import Author, candidate
from chat_helpers import DESIGN, Desk, actions, blocks, said, step
from engine_helpers import World, connect

from freppy.chat import Chats
from freppy.engine import Conflict, Engine
from freppy.models import ChatConfig

CHECK = ("check_design", {"design": "tiny"})
BUILD = ("build_board", {"description": "a blinky with one LED"})


async def test_stop_during_a_check(desk):
    world = World()
    world.worker.block["review"] = asyncio.Event()
    d = desk(step("", CHECK), world=world)
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "review" in world.worker.calls)
    with pytest.raises(Conflict):
        d.chats.send(chat.id, "hello?")
    chat = await d.chats.stop(chat.id)
    assert (chat.status, actions(chat)[0].status) == ("idle", "cancelled")
    assert d.engine.get(chat.run_ids[0]).status == "cancelled"
    assert said(chat)[-1].startswith("Stopped. The check was cancelled")


async def test_a_check_goes_on_after_a_stop(desk):
    world = World()
    world.worker.block["review"] = asyncio.Event()
    d = desk(step("", CHECK), step("", CHECK), step("Done."), world=world)
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "review" in world.worker.calls)
    await d.chats.stop(chat.id)
    world.worker.block.clear()
    chat = await d.say("go on with the check", chat)
    assert len(chat.run_ids) == 1
    assert world.counts["facts"] == 1


async def test_stop_during_a_build_keeps_its_boards(desk):
    author = Author(candidate("c1"), candidate("c2"))
    author.hang = asyncio.Event()
    d = desk(step("", BUILD), author=author)
    chat = d.chats.create()
    d.chats.send(chat.id, "build a blinky")
    async with asyncio.timeout(3):
        await author.hang.wait()
    chat = await d.chats.stop(chat.id)
    assert (chat.status, actions(chat)[0].status) == ("idle", "passed")
    assert d.engine.builds.get(chat.build_ids[0]).best == "c1"
    assert "Nobody has proven" in said(chat)[-1]


async def test_stop_before_a_build_has_boards(desk):
    author = Author(candidate("c1"))
    author.worker.block["author.netlist"] = asyncio.Event()
    d = desk(step("", BUILD), author=author)
    chat = d.chats.create()
    d.chats.send(chat.id, "build a blinky")
    await d.settle(chat.id, lambda c: "author.netlist" in author.worker.calls)
    chat = await d.chats.stop(chat.id)
    assert (chat.status, actions(chat)[0].status) == ("idle", "cancelled")


async def test_stop_while_the_model_thinks(desk):
    d = desk(step("Never said."))
    d.gate = asyncio.Event()
    chat = d.chats.create()
    d.chats.send(chat.id, "hi")
    await asyncio.sleep(0.02)
    chat = await d.chats.stop(chat.id)
    assert (chat.status, said(chat)) == ("idle", ["Stopped."])


async def test_stop_while_a_repair_waits(desk):
    d = desk(step("", CHECK), step("Look at it."), world=World(check_fix=connect()))
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "Look at it." in said(c))
    chat = await d.chats.stop(chat.id)
    assert (chat.status, d.engine.get(chat.run_ids[0]).status) == ("idle", "cancelled")


async def test_the_user_can_ask_to_stop_a_waiting_check(desk):
    d = desk(
        step("", CHECK), step("Look."), step("", "stop_job"), step("It is stopped."),
        world=World(check_fix=connect()),
    )  # fmt: skip
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "Look." in said(c))
    d.chats.send(chat.id, "stop it")
    chat = await d.chats.wait(chat.id)
    assert [a.status for a in actions(chat)] == ["cancelled", "passed"]
    assert said(chat)[-1] == "It is stopped."


async def test_stop_on_an_open_question(desk):
    d = desk(step("", ask={"question": "Which?", "options": []}))
    chat = await d.say("check")
    assert (await d.chats.stop(chat.id)).status == "idle"


async def test_shutdown_marks_the_turn_and_a_new_server_goes_on(desk, tmp_path):
    world = World()
    world.worker.block["review"] = asyncio.Event()
    d = desk(step("", CHECK), world=world)
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "review" in world.worker.calls)
    await d.chats.shutdown()
    await d.engine.shutdown()
    fresh = Desk(tmp_path, [step("", CHECK), step("Done now.")])
    chat = fresh.chats.get(chat.id)
    assert (chat.status, chat.items[-1].kind, actions(chat)[0].status) == ("idle", "error", "error")
    chat = await fresh.say("go on", chat)
    assert len(chat.run_ids) == 1
    assert said(chat)[-1].startswith("Done now.")


async def test_engine_shutdown_first_is_an_interruption_too(desk):
    world = World()
    world.worker.block["review"] = asyncio.Event()
    d = desk(step("", CHECK), world=world)
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    await d.settle(chat.id, lambda c: "review" in world.worker.calls)
    await d.engine.shutdown()
    chat = await d.chats.wait(chat.id)
    assert (chat.status, chat.items[-1].kind) == ("idle", "error")


async def test_a_crash_loses_at_most_the_step(desk, tmp_path):
    d = desk(step("First."), step("Second."))
    chat = await d.say("one")
    folder = tmp_path / ".freppy" / "chats" / chat.id
    log = folder / "events.jsonl"
    working = {**json.loads(log.read_text().splitlines()[-1]), "seq": 99}
    working["chat"]["status"] = "working"
    log.write_text(log.read_text() + json.dumps(working) + '\n{"seq": 100, "ts"')
    head = json.loads((folder / "chat.json").read_text()) | {"status": "working"}
    (folder / "chat.json").write_text(json.dumps(head))
    fresh = Chats(Engine(tmp_path, d.engine.modules))
    [listed] = fresh.listing()
    assert listed.status == "idle"
    again = fresh.get(chat.id)
    assert [i.kind for i in again.items] == ["user", "say", "error"]
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert events[-1]["seq"] == 99 + len(events) - len(log.read_text().splitlines()) + 2
    assert said(await d.say("two", again))[-1] == "Second."


async def test_a_chat_active_elsewhere_is_left_alone(desk, tmp_path):
    d = desk(step("Hi."))
    d.gate = asyncio.Event()
    chat = d.chats.create()
    d.chats.send(chat.id, "hi")
    other = Chats(Engine(tmp_path, d.engine.modules))
    assert other.get(chat.id).status == "working"
    with pytest.raises(Conflict, match="another process"):
        other.send(chat.id, "me too")
    with pytest.raises(Conflict):
        d.chats.delete(chat.id)
    seen = asyncio.create_task(anext(other.subscribe(chat.id, after=3)))
    d.gate.set()
    await d.chats.wait(chat.id)
    assert (await asyncio.wait_for(seen, 3)).seq == 4


async def test_money(desk):
    world, author = World(cost=0.3), Author(candidate("c1"))
    d = desk(
        step("", CHECK), step("Done."), step("", BUILD), step("No money."),
        world=world, author=author, cost=0.1,
    )  # fmt: skip
    chat = d.chats.create(ChatConfig(max_cost_usd=1.4))
    chat = await d.say("check tiny", chat)
    run = d.engine.get(chat.run_ids[0])
    assert run.config.max_cost_usd == pytest.approx(1.2 * 0.9)
    own = 0.1 * len(d.model.calls)
    assert chat.usage.cost_usd == pytest.approx(own + run.usage.cost_usd)
    assert actions(chat)[0].usage.cost_usd == pytest.approx(run.usage.cost_usd)
    d.chats.update(chat.id, {"config": ChatConfig(max_cost_usd=chat.usage.cost_usd + 0.11)})
    chat = await d.say("build a blinky", chat)
    assert chat.build_ids == []
    calls = len(d.model.calls)
    d.chats.update(chat.id, {"config": ChatConfig(max_cost_usd=0.5)})
    chat = await d.say("and now?", chat)
    assert "budget of this chat is used up" in said(chat)[-1]
    assert len(d.model.calls) == calls


async def test_titles_and_long_conversations(desk):
    d = desk(*[step("word " * 700) for _ in range(12)])
    chat = await d.say("Check \n my tiny " + "very " * 30 + "long board")
    assert chat.title.startswith("Check my tiny very") and len(chat.title) <= 60
    for n in range(11):
        chat = await d.say(f"message {n}", chat)
    assert max(map(len, d.prompts)) < 30_000
    talk = blocks(d.prompts[-1])["conversation, oldest first"]
    assert talk[0]["text"].startswith("Check") and "left out" in talk[1]["text"]
    assert talk[-1]["text"] == "message 10"


async def test_the_design_can_be_set_from_the_page(desk):
    d = desk(step("Tiny."))
    chat = d.chats.create(design_path=DESIGN)
    await d.say("what is this", chat)
    assert blocks(d.prompts[0])["state"]["active_design"]["path"] == DESIGN


async def test_a_chat_about_an_earlier_check(desk):
    world = World(cost=0.3)
    d = desk(step("EN floats."), step("", ("check_design", {"deep": True})), step("Deep."),
             world=world, cost=0.1)  # fmt: skip
    old = d.engine.create_run(DESIGN)
    with pytest.raises(Conflict):
        d.chats.create(run_id=old.id)
    d.engine.start(old.id)
    old = await d.engine.wait(old.id)
    assert old.usage.cost_usd > 0
    chat = d.chats.create(run_id=old.id)
    assert (chat.run_ids, chat.design_path, chat.status) == ([old.id], DESIGN, "idle")
    assert (actions(chat)[0].run_id, actions(chat)[0].status) == (old.id, old.status)
    assert chat.items[0].targets[0].run_id == old.id
    assert d.chats.get(chat.id).usage.cost_usd == 0
    chat = await d.say("what is wrong", chat)
    assert blocks(d.prompts[-1])["state"]["last_check"]["run"] == old.id
    assert chat.usage.cost_usd == pytest.approx(0.1)
    chat = await d.say("read every datasheet", chat)
    more = d.engine.get(old.id).usage.cost_usd - old.usage.cost_usd
    assert chat.run_ids == [old.id] and more >= 0
    assert chat.usage.cost_usd == pytest.approx(0.1 * len(d.model.calls) + more)


async def test_a_chat_about_an_earlier_build(desk):
    d = desk(step("", ("build_again", {"change": "smaller"})), step("Done."))
    old = d.engine.builds.create("a blinky")
    d.engine.builds.start(old.id)
    old = await d.engine.builds.wait(old.id)
    chat = d.chats.create(build_id=old.id)
    assert (chat.build_ids, chat.items[0].targets[0].candidate_id) == ([old.id], "c1")
    chat = await d.say("make it smaller", chat)
    assert len(chat.build_ids) == 2
    assert d.author.calls[-1][0].startswith("a blinky\n")
    with pytest.raises(ValueError):
        d.chats.create(run_id=old.id, build_id=old.id)
