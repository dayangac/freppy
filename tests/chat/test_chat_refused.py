"""Calls that are refused before they run."""

import json

import pytest
from chat_helpers import actions, blocks, said, step
from test_chat_beside import Running

WRONG = ("find", {"kind": "part", "query": "R1", "source": "design"})
RIGHT = ("find", {"kind": "part", "query": "R1"})
GAVE_UP = "I cannot look up R1, the lookup failed."


def record(d, chat):
    log = d.engine.root / ".freppy" / "chats" / chat.id / "refused.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()]


def with_design(d):
    return d.chats.create(design_path="tiny.kicad_sch")


@pytest.mark.parametrize("wrong", [WRONG, ("lookup", {"ref": "R1"})])
async def test_a_wrong_call_gets_one_more_step(desk, wrong):
    d = desk(step("", wrong), step(GAVE_UP), step("", RIGHT), step("A resistor."))
    chat = await d.say("what is R1?", with_design(d))
    assert said(chat) == ["A resistor."]
    assert [a.name for a in actions(chat)] == ["find"]
    for prompt in d.prompts[1:3]:
        refused = blocks(prompt)[f"result of {wrong[0]}"]
        assert refused["ok"] is False and refused["right_form"]
        assert "ask for it again now" in prompt
        assert "Do not ask for the same action" not in prompt
    assert "Do not ask for the same action" in d.prompts[3]


async def test_a_wrong_call_beside_a_job_gets_one_more_step(desk):
    steps = step("", WRONG), step(GAVE_UP), step("", RIGHT), step("A resistor."), step("One fault.")
    r = await Running(desk, *steps).start()
    r.send("what is R1?")
    chat = await r.until(lambda c: "A resistor." in said(c)[-1])
    assert said(chat)[1:] == ["A resistor."] and r.run.status == "running"
    r.end()
    assert said(await r.ended())[-1].startswith("One fault.")


async def test_another_action_in_between_does_not_hide_the_wrong_one(desk):
    d = desk(step("", WRONG), step("", "list_designs"), step(GAVE_UP), step("", RIGHT), step("Ok."))
    assert said(await d.say("what is R1?", with_design(d))) == ["Ok."]


async def test_the_further_step_comes_only_once(desk):
    d = desk(step("", WRONG), step(GAVE_UP), step(GAVE_UP))
    assert said(await d.say("what is R1?", with_design(d))) == [GAVE_UP]


async def test_a_question_back_waits_for_the_further_step_too(desk):
    ask = step("", ask={"question": "Which R1?", "options": []})
    d = desk(step("", WRONG), ask, step("", RIGHT), step("A resistor."))
    assert said(await d.say("what is R1?", with_design(d))) == ["A resistor."]


async def test_wrong_calls_end_with_the_steps(desk):
    d = desk(*[step("", WRONG)] * 7, step(GAVE_UP))
    assert said(await d.say("what is R1?", with_design(d))) == [GAVE_UP]


async def test_the_right_form_names_fields_and_values(desk):
    d = desk(step("", WRONG), step("", ("fnd", {})), step("", RIGHT), step("Ok."))
    await d.say("what is R1?", with_design(d))
    form = blocks(d.prompts[1])["result of find"]["right_form"]
    assert "'finding'|'part'|'net'|'layout'" in form and "'check'|'build'" in form
    assert "query" in form and "required" in form
    assert blocks(d.prompts[2])["result of fnd"]["right_form"] == form


async def test_refused_calls_are_kept_in_the_record_only(desk):
    long = ("find", {"kind": "part", "query": "x" * 5000})
    d = desk(step("", WRONG, long), step("", "stop_everything"), step("", RIGHT), step("Ok."))
    chat = await d.say("what is R1?", with_design(d))
    one, two, three = record(d, chat)
    assert (one["name"], json.loads(one["args"])) == WRONG
    assert "source" in one["reason"] and len(two["args"]) <= 1000
    assert three["name"] == "stop_everything" and "unknown action" in three["reason"]
    assert [i.kind for i in chat.items] == ["user", "action", "say"]


async def test_a_refusal_by_the_running_job_is_kept_too(desk):
    r = await Running(desk, step("", ("relayout", {"smaller": True})), step("Not now.")).start()
    r.send("make it smaller")
    chat = await r.until(lambda c: "Not now." in said(c))
    [kept] = record(r.d, chat)
    assert kept["name"] == "relayout" and "is running" in kept["reason"]
    await r.d.chats.stop(r.id)


async def test_a_good_call_in_the_same_step_does_not_hide_the_wrong_one(desk):
    both = step("", ("lookup", {"ref": "R1"}), "list_designs")
    d = desk(both, step(GAVE_UP), step("", RIGHT), step("A resistor."))
    assert said(await d.say("what is R1?", with_design(d))) == ["A resistor."]
