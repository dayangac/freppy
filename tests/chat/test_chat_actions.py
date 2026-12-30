import asyncio

import pytest
from build_helpers import Author, candidate
from chat_helpers import DESIGN, actions, blocks, said, step
from engine_helpers import World, claim, connect

from freppy.chat import describe
from freppy.chat.agent import join_plan
from freppy.models import Location, Run, RunConfig, RunStatus, Severity

CHECK = ("check_design", {"design": "tiny"})
BUILD = ("build_board", {"description": "a blinky with one LED"})


def last_result(desk):
    found = [v for k, v in blocks(desk.prompts[-1]).items() if k.startswith("result of")]
    return found[-1]


async def test_list_and_open(desk):
    d = desk(
        step("", "list_designs"),
        step("", ("open_design", {"design": "TINY"})),
        step("Two parts.", finished=True),
    )
    chat = await d.say("open tiny")
    assert (chat.status, chat.design_path) == ("idle", DESIGN)
    assert [(a.name, a.status, a.summary) for a in actions(chat)] == [
        ("list_designs", "passed", "1 design in the workspace"),
        ("open_design", "passed", "tiny: 2 parts, 2 nets"),
    ]
    found = last_result(d)["data"]
    assert found["last_check"] == "never checked"
    assert found["parts_list"] == [{"ref": "U1", "value": "REG"}, {"ref": "R1", "value": "10k"}]
    assert blocks(d.prompts[-1])["state"]["active_design"]["parts"] == 2


async def test_check_goes_through_the_engine(desk):
    d = desk(step("Checking tiny.", CHECK), step("EN floats.", finished=True))
    chat = await d.say("check tiny")
    [action] = actions(chat)
    run = d.engine.get(chat.run_ids[0])
    assert (action.run_id, action.status, run.config.require_approval) == (run.id, "failed", True)
    assert "1 error and 0 warnings unresolved" in action.summary
    data = last_result(d)["data"]
    assert [f["title"] for f in data["worst_findings"]] == ["EN floats"]
    item = next(i for i in chat.items if i.action)
    assert [(t.tab, t.run_id) for t in item.targets] == [("findings", run.id)]
    assert [i.kind for i in chat.items] == ["user", "say", "action", "say"]


async def test_a_deep_check_continues_the_standard_one(desk):
    d = desk(
        step("", CHECK), step("Done."), step("", ("check_design", {"deep": True})), step("Deep.")
    )
    chat = await d.say("check tiny")
    chat = await d.say("read all datasheets", chat)
    assert len(chat.run_ids) == 1
    assert d.engine.get(chat.run_ids[0]).config.deep
    assert d.world.counts["review"] == 1


async def test_build_and_build_again(desk):
    d = desk(
        step("", BUILD),
        step("A 20 mm board."),
        step("", ("build_again", {"change": "add a second LED", "layouts": 5})),
        step("Two."),
        step("", ("build_again", {"change": "use a red LED"})),
        step("Red."),
    )
    chat = await d.say("build a blinky with one LED")
    [action] = actions(chat)
    assert (action.build_id, action.status) == (chat.build_ids[0], "passed")
    item = next(i for i in chat.items if i.action)
    assert (item.targets[0].tab, item.targets[0].candidate_id) == ("board", "c1")
    data = last_result(d)["data"]
    assert data["kicad_drc"] == "accepted"
    assert data["board"]["parts_list"]
    chat = await d.say("add a second LED", chat)
    chat = await d.say("red LED", chat)
    specs = [c[0] for c in d.author.calls]
    assert specs[0] == "a blinky with one LED"
    assert specs[1].startswith(specs[0]) and "1. add a second LED" in specs[1]
    assert "1. add a second LED\n2. use a red LED" in specs[2]
    assert [c[2] for c in d.author.calls] == [1, 5, 1]
    assert {d.engine.builds.get(b).config.machine for b in chat.build_ids} == {"jlcpcb-2layer"}


def test_changes_are_joined_in_order():
    text = join_plan("a blinky", ["smaller", "red"])
    assert text.startswith("a blinky\n") and "1. smaller\n2. red" in text
    assert join_plan("a blinky", []) == "a blinky"


async def test_find_everything(desk):
    d = desk(
        step("", CHECK),
        step("", *[("find", {"kind": k, "query": q}) for k, q in (
            ("finding", "en-floating"), ("part", "u1"), ("net", "vcc"), ("part", "10k"))]),
        step("", BUILD),
        step("", ("find", {"kind": "layout", "query": "c2"}),
             ("find", {"kind": "layout", "query": "best"}),
             ("find", {"kind": "layout", "query": "all"}),
             ("find", {"kind": "part", "query": "R1", "source": "check"})),
        step("Done."),
    )  # fmt: skip
    chat = await d.say("check tiny, then build a blinky")
    results = [v for p in d.prompts for k, v in blocks(p).items() if k == "result of find"]
    assert [a.status for a in actions(chat) if a.name == "find"] == ["passed"] * 8
    summaries = [a.summary for a in actions(chat) if a.name == "find"]
    assert summaries == ["1 finding", "Part U1", "Net VCC", "Part R1", "Layout c2", "Layout c1",
                         "2 layouts", "Part R1"]  # fmt: skip
    assert results


async def test_part_data_names_pins_neighbours_findings_and_facts(desk):
    d = desk(step("", CHECK), step("", ("find", {"kind": "part", "query": "U1"})), step("Done."))
    await d.say("check tiny")
    data = last_result(d)["data"]
    assert data["pins"][0]["also_on_net"][0].startswith("R1 pin 1 (through R1 to net GND")
    assert data["pins"][2]["net"] is None
    assert [f["id"] for f in data["findings"]] == ["en-floating"]
    assert data["datasheet"]["source"] == "reg.pdf"


async def test_show_and_targets(desk):
    target = {"tab": "circuit", "refs": ["U1"], "nets": ["VCC"]}
    d = desk(
        step("", CHECK),
        step("EN floats.", ("show", {"tab": "findings", "finding": "en-floating"}),
             targets=[target, {"tab": "board", "refs": ["X9"]}], finished=True),
    )  # fmt: skip
    chat = await d.say("check tiny")
    say, shown = chat.items[-2:]
    assert [(t.tab, t.refs, t.nets) for t in say.targets] == [("circuit", ["U1"], ["VCC"])]
    assert shown.targets[0].finding_id == "en-floating"
    assert chat.status == "idle"


@pytest.mark.parametrize(
    ("call", "says"),
    [
        (("rm_rf", {}), "unknown action"),
        (("approve_repair", {"finding": "en-floating"}), "unknown action"),
        (("find", {"kind": "part"}), "query"),
        (("find", {"kind": "file", "query": "x"}), "kind"),
        (("check_design", {"design": "tiny", "require_approval": False}), "require_approval"),
        (("build_board", {"description": "x" * 9000}), "description"),
        (("build_board", {"description": "blinky", "layouts": 0}), "layouts"),
        (("open_design", {"design": "../../etc/passwd"}), "no design"),
        (("check_design", {"design": "nope"}), "no design"),
        (("find", {"kind": "part", "query": "D7"}), "no part"),
        (("find", {"kind": "finding", "query": "D7"}), "has not been checked"),
        (("find", {"kind": "layout", "query": "all"}), "not built"),
        (("build_again", {"change": "smaller"}), "not built"),
        (("show", {"tab": "board"}), "nothing is open"),
        (("stop_job", {}), "nothing is running"),
    ],
)
async def test_refused_actions_go_back_to_the_model(desk, call, says):
    # A call in a wrong form gets a further step.
    d = desk(step("", call), *[step("I could not do that.")] * 2)
    chat = await d.say("go")
    result = last_result(d)
    assert (result["ok"], says in result["error"]) == (False, True), result
    assert (chat.run_ids, chat.build_ids) == ([], [])
    assert said(chat) == ["I could not do that."]


async def test_step_limit(desk):
    d = desk(*[step("", "list_designs") for _ in range(20)])
    chat = await d.say("go")
    assert len(d.prompts) == 8
    assert "stopped after 8 steps" in said(chat)[-1]
    assert (chat.status, len(actions(chat))) == ("idle", 7)


async def test_promise_without_action_gets_one_more_step(desk):
    d = desk(step("I will look.", finished=False), step("Here it is."))
    assert said(await d.say("go")) == ["I will look.", "Here it is."]


async def test_too_many_actions_and_jobs(desk):
    d = desk(step("", *["list_designs"] * 9), *[step("", BUILD) for _ in range(4)], step("Enough."))
    chat = await d.say("build it many times")
    assert len([a for a in actions(chat) if a.name == "list_designs"]) == 4
    assert len(chat.build_ids) == 3
    assert "only 3 jobs" in last_result(d)["error"]


async def test_question_with_options(desk):
    ask = {"question": "Which one?", "options": ["tiny", "other"]}
    d = desk(step("", ask=ask), step("Fine."))
    chat = await d.say("check it")
    assert (chat.status, chat.items[-1].kind) == ("waiting", "ask")
    assert chat.items[-1].options == ["tiny", "other"]
    chat = await d.say("tiny", chat)
    assert chat.status == "idle"


async def test_jobs_need_the_users_own_request(desk):
    d = desk(step("", CHECK), step("Shall I check it?"), consent=False)
    chat = await d.say("why is D1 wrong?")
    assert (chat.run_ids, actions(chat)) == ([], [])
    assert "did not ask" in last_result(d)["error"]


async def test_unchecked_parts_and_unproven_circuit_are_always_said(desk):
    world = World(check_fix=None)
    world.design.part("U1").pin("3").net = "VCC"
    d = desk(step("", CHECK), step("It passed."), step("", BUILD), step("Ready."), world=world)
    chat = await d.say("check tiny")
    run = d.engine.get(chat.run_ids[0])
    if run.unchecked_parts:
        assert f"{len(run.unchecked_parts)} part" in said(chat)[-1]
        assert "not checked against a datasheet" in actions(chat)[0].summary
    chat = await d.say("build a blinky", chat)
    assert said(chat)[-1].startswith("Ready.\n\nNobody has proven")


async def test_failed_build_reports_why(desk):
    author = Author(candidate("c1", legal=False))
    d = desk(step("", BUILD), step("It failed."), author=author)
    chat = await d.say("build a blinky")
    assert actions(chat)[0].status == "failed"
    assert "Nobody has proven" not in said(chat)[-1]
    assert last_result(d)["data"]["reasons"]


async def test_model_failure_ends_the_turn(desk):
    from freppy.interfaces import WorkerError

    d = desk(WorkerError("overloaded"), step("Back."))
    chat = await d.say("hi")
    assert (chat.status, chat.items[-1].kind) == ("idle", "error")
    assert "overloaded" in chat.items[-1].text
    assert said(await d.say("again", chat)) == ["Back."]


async def test_repair_is_approved_from_the_page_only(desk):
    world = World(check_fix=connect())
    d = desk(
        step("", CHECK),
        step("It ties EN to VCC."),
        step("Use the button."),
        step("Repaired on a copy."),
        world=world,
    )
    chat = await d.say("check tiny")
    await d.settle(chat.id, lambda c: "It ties EN to VCC." in said(c))
    assert d.chats.get(chat.id).status == "waiting"
    assert actions(d.chats.get(chat.id))[0].status == "waiting"
    d.chats.send(chat.id, "yes, approve it")
    await d.settle(chat.id, lambda c: "Use the button." in said(c))
    run = d.engine.get(chat.run_ids[0] if chat.run_ids else d.chats.get(chat.id).run_ids[0])
    assert run.status == "waiting"
    d.approve(d.chats.get(chat.id))
    chat = await d.chats.wait(chat.id)
    assert said(chat)[-1].startswith("Repaired on a copy.")
    assert chat.status == "idle"
    assert [a.outcome for a in d.engine.get(run.id).repairs] == ["accepted"]
    explain = next(i for i in chat.items if i.text == "It ties EN to VCC.")
    assert explain.targets[0].finding_id == "en-floating"


async def test_two_chats_at_once(desk):
    d = desk()
    d.steps = lambda: None
    d.model._fn = lambda call: (
        {"reason": "", "asked": True}
        if call.label == "chat.consent"
        else step("One done.")
        if "result of check" in call.prompt
        else step("Two done.")
        if "result of build" in call.prompt
        else step("", CHECK)
        if "check tiny" in call.prompt
        else step("", BUILD)
    )
    one, two = d.chats.create(), d.chats.create()
    d.chats.send(one.id, "check tiny")
    d.chats.send(two.id, "a blinky please")
    one, two = await asyncio.gather(d.chats.wait(one.id), d.chats.wait(two.id))
    assert (len(one.run_ids), one.build_ids) == (1, [])
    assert (two.run_ids, len(two.build_ids)) == ([], 1)
    assert said(one)[-1].startswith("One done.") and said(two)[-1].startswith("Two done.")


async def test_verified_claims_are_explained_with_evidence(desk):
    d = desk(
        step("", CHECK),
        step("", ("find", {"kind": "finding", "query": "R1 small"})),
        step("R1."),
        world=World(claims=[claim()]),
    )
    await d.say("check tiny")
    found = last_result(d)["data"]["findings"][0]
    assert (found["id"], found["evidence"][0]["page"]) == ("m1", 7)


async def test_an_explanation_that_comes_too_late_is_dropped(desk):
    def late(call):
        d.approve(d.chats.get(chat.id))
        return step("Approve or reject it.")

    d = desk(step("", CHECK), late, step("Repaired."), world=World(check_fix=connect()))
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    chat = await d.chats.wait(chat.id)
    assert [t.split("\n")[0] for t in said(chat)] == ["Repaired."]


async def test_a_check_without_repairs_ends_by_itself(desk):
    call = ("check_design", {"design": "tiny", "repair": False})
    d = desk(step("", call), step("EN floats."), world=World(check_fix=connect()))
    chat = await d.say("check tiny, but do not repair anything")
    run = d.engine.get(chat.run_ids[0])
    assert (chat.status, run.config.repair, run.status) == ("idle", False, "failed")


async def test_a_question_during_an_explanation_is_answered_instead(desk):
    def slow(call):
        d.chats.send(chat.id, "why is U1 wrong?")
        return step("A long explanation.")

    def answer(call):
        assert "result of check_design" in call.prompt and "why is U1 wrong?" in call.prompt
        return step("EN has no net.")

    d = desk(step("", CHECK), slow, answer, world=World(check_fix=connect()))
    chat = d.chats.create()
    d.chats.send(chat.id, "check tiny")
    chat = await d.settle(chat.id, lambda c: said(c))
    assert said(chat) == ["EN has no net."]
    await d.chats.stop(chat.id)


async def test_an_unchecked_design_can_be_shown(desk):
    d = desk(step("", ("open_design", {"design": "tiny"})), step("Here.", targets=[
        {"tab": "circuit", "refs": ["U1"]}]))  # fmt: skip
    chat = await d.say("open tiny")
    assert [(t.design_path, t.run_id) for i in chat.items for t in i.targets] == [
        (DESIGN, None)
    ] * 2


async def test_connections_are_followed_through_two_pin_parts(desk):
    d = desk(step("", CHECK), step("", ("find", {"kind": "finding", "query": "m1"})), step("ok"),
             world=World(claims=[claim()]))  # fmt: skip
    await d.say("check tiny")
    [part] = last_result(d)["data"]["findings"][0]["connections_now"]
    assert part["pins"][0]["also_on_net"] == ["U1 pin 1 VCC"]
    design = d.world.design
    assert describe._others(design, "VCC", "U1", "1") == [
        "R1 pin 1 (through R1 to net GND: U1 pin 2 GND)"
    ]


@pytest.mark.parametrize(
    ("messages", "title"),
    [
        (["What boards are here?"], ""),
        (["What boards are here?", "tell me about Tiny please"], "tell me about Tiny please"),
        (["hello", "build a small lamp"], "build a small lamp"),
    ],
)
async def test_the_title_names_the_subject(desk, messages, title):
    d = desk()
    d.model._fn = lambda call: (
        {"reason": "", "asked": True} if call.label == "chat.consent"
        else step("", BUILD) if "small lamp" in call.prompt and "result of" not in call.prompt
        else step("ok")
    )  # fmt: skip
    chat = d.chats.create()
    for message in messages:
        chat = await d.say(message, chat)
    assert chat.title == title


async def test_the_field_view(desk):
    shown = {"tab": "frep", "refs": ["R1"]}
    d = desk(
        step("", ("show", shown)),
        step("No board."),
        step("", BUILD),
        step("", ("show", shown | {"layout": "c1", "refs": []}), finished=True),
    )
    d.chats.update((chat := d.chats.create()).id, {"design_path": DESIGN})
    await d.say("show the field", chat)
    assert "only a circuit" in last_result(d)["error"]
    chat = await d.say("build a blinky", chat)
    [target] = chat.items[-1].targets or chat.items[-2].targets
    assert (target.tab, target.build_id, target.candidate_id) == ("frep", chat.build_ids[0], "c1")


async def test_a_fresh_result_is_short_and_names_unchecked_parts_once(desk):
    def many(design):
        return [claim(f"x{n}", title=f"Fault {n}").model_copy(update={"origin": "check",
                "locations": [Location(ref="R1", net=f"N{n}")]}) for n in range(6)]  # fmt: skip

    d = desk(step("", CHECK), step("7 errors."), step("More."),
             world=World(extra_checks=many, silent=lambda design: ()))  # fmt: skip
    chat = await d.say("check tiny")
    run = d.engine.get(chat.run_ids[0])
    data = last_result(d)["data"]
    assert len(data["worst_findings"]) == 3 and data["other_open_findings"]["errors"] >= 1
    assert data["status"] == "finished, the board has open findings"
    fresh = d.prompts[-1]
    if run.unchecked_parts:
        assert '"parts_without_datasheet"' not in fresh
        assert said(chat)[-1].count("not checked against a datasheet") == 1
    await d.say("and the others?", chat)
    assert len(blocks(d.prompts[-1])["state"]["last_check"]["findings"]) > 3


def test_unchecked_parts_stay_out_of_a_fresh_result():
    run = Run(id="r", design_path="x", config=RunConfig(), created=0, status=RunStatus.passed,
              unchecked_parts=["U1", "U2"])  # fmt: skip
    assert "datasheet" not in str(describe.fresh_check(run))
    assert "2 parts were not checked" in describe.check_outcome(run)
    run.status = RunStatus.error
    assert describe.fresh_check(run)["status"].startswith("broke off")


def test_an_unmarked_supply_is_no_proof_of_a_broken_board():
    def native(rule, ref):
        return claim(ref, title=rule).model_copy(update={"origin": "native", "rule": rule,
                     "severity": Severity.error, "locations": [Location(ref=ref)]})  # fmt: skip

    findings = [native("erc_power_pin_not_driven", "U1"), native("erc_power_pin_not_driven", "M1"),
                native("drc_shorting_items", "R7")]  # fmt: skip
    run = Run(id="r", design_path="x", config=RunConfig(), created=0, status=RunStatus.failed,
              findings=findings)  # fmt: skip
    worst = describe.fresh_check(run)["worst_findings"]
    assert worst[0]["refs"] == ["R7"] and "meaning" not in worst[0]
    assert all("PWR_FLAG" in line["meaning"] for line in worst[1:])


async def test_the_warning_about_the_circuit_comes_once(desk):
    d = desk(step("", BUILD), step("Done. The circuit is not proven."))
    chat = await d.say("build a blinky")
    assert said(chat)[-1] == "Done. The circuit is not proven."
    assert "leave their subject out" in d.prompts[-1]
