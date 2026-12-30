import asyncio

from build_helpers import Author, candidate
from chat_helpers import actions, blocks, said, step

from freppy.models import ChatConfig, Outline

BUILD = ("build_board", {"description": "a blinky"})
CIRCLE = Outline(shape="circle", width=40)


def relayout(**args):
    return step("", ("relayout", args))


async def test_the_settings_of_the_chat_go_into_each_build(desk):
    d = desk(
        step("", BUILD),
        step("Done."),
        step("", ("build_again", {"change": "red LED"})),
        step("Red."),
    )
    chat = d.chats.create(ChatConfig(outline=CIRCLE, layers=1))
    chat = await d.say("build a blinky", chat)
    await d.say("red LED", chat)
    assert d.author.shapes == [(CIRCLE, 1)] * 2


async def test_new_layouts_are_free_and_follow_each_other(desk):
    d = desk(
        step("", BUILD), step("Done."),
        relayout(layers=1), step("One layer."),
        relayout(shape="circle", width=40), step("Round."),
        step("", ("build_again", {"change": "red LED"})), step("Red."),
        cost=0.01,
    )  # fmt: skip
    chat = await d.say("build a blinky")
    chat = await d.say("single layer", chat)
    result = blocks(d.prompts[-1])["result of build"]["data"]
    assert (result["layers_asked"], result["cost_usd"]) == (1, 0)
    assert "cost nothing" in said(chat)[-1]
    chat = await d.say("make it a circle of 40 mm", chat)
    assert [(c[2], c[3]) for c in d.author.relaid] == [(None, 1), (CIRCLE, 1)]
    assert len(d.author.calls) == 1
    builds = [d.engine.builds.get(b) for b in chat.build_ids]
    assert [b.parent for b in builds] == [None, builds[0].id, builds[1].id]
    assert [a.name for a in actions(chat)] == ["build_board", "relayout", "relayout"]
    chat = await d.say("red LED", chat)
    assert d.author.shapes[-1] == (CIRCLE, 1)
    assert "single" not in d.author.calls[-1][0]


async def test_no_money_is_needed_for_a_new_layout(desk):
    d = desk(step("", BUILD), step("Done."), relayout(layers=1), step("One layer."), cost=0.01)
    chat = d.chats.create(ChatConfig(max_cost_usd=0.10))
    chat = await d.say("build a blinky", chat)
    chat = await d.say("single layer", chat)
    assert len(d.author.relaid) == 1


async def test_a_new_layout_needs_the_users_request(desk):
    d = desk(step("", BUILD), step("Done."), relayout(layers=1), step("I can do that."))
    chat = await d.say("build a blinky")
    d.consent = False
    await d.say("how many layers does it have?", chat)
    assert not d.author.relaid


async def test_smaller(desk):
    d = desk(
        step("", BUILD), step("Done."),
        relayout(smaller=True), step("Fitted."),
        relayout(smaller=True), step("Smaller."),
        relayout(smaller=True), step("Smaller."),
    )  # fmt: skip
    square = [(0, 0), (30, 0), (30, 20), (0, 20)]
    for c in d.author.found:
        c.design.board.outline = [square]
    chat = await d.say("build a blinky")
    for _ in range(3):
        chat = await d.say("make it smaller", chat)
    shapes = [c[2] for c in d.author.relaid]
    assert [(s.shape, s.width, s.height) for s in shapes] == [
        ("fit", None, None), ("rect", 24, 16), ("rect", 19.2, 12.8),
    ]  # fmt: skip
    result = blocks(d.prompts[-1])["result of build"]["data"]
    assert result["size_before"] == {"width_mm": 30, "height_mm": 20}


async def test_a_layout_that_does_not_fit_gives_way_to_the_one_before(desk):
    d = desk(
        step("", BUILD), step("Done."),
        relayout(shape="rect", width=5, height=5), step("It does not fit."),
        relayout(layers=1), step("One layer."),
    )  # fmt: skip
    chat = await d.say("build a blinky")
    good, d.author.found = d.author.found, [candidate("c1", legal=False, design=False)]
    chat = await d.say("5 by 5 mm", chat)
    assert actions(chat)[-1].status == "failed"
    d.author.found = good
    chat = await d.say("single layer", chat)
    assert d.author.relaid[-1][2:4] == (None, 1)
    builds = [d.engine.builds.get(b) for b in chat.build_ids]
    assert builds[2].parent == builds[0].id


async def test_refusals_go_back_to_the_model(desk):
    d = desk(step("", BUILD), step("Done."), relayout(), relayout(layers=4), step("Not possible."))
    chat = await d.say("build a blinky")
    await d.say("four layers", chat)
    errors = [blocks(p)["result of relayout"]["error"] for p in d.prompts[-2:]]
    assert "say what to change" in errors[0] and "at most 2 layers" in errors[1]


async def test_a_build_without_a_saved_circuit(desk):
    author = Author(candidate("c1"))
    author.plan = None
    d = desk(step("", BUILD), step("Done."), relayout(layers=1), step("No."), author=author)
    chat = await d.say("build a blinky")
    await d.say("single layer", chat)
    assert "no saved circuit" in blocks(d.prompts[-1])["result of relayout"]["error"]


async def test_stop_a_new_layout(desk):
    d = desk(step("", BUILD), step("Done."), relayout(layers=1), step("Stopped."))
    chat = await d.say("build a blinky")
    d.author.hang = asyncio.Event()
    d.chats.send(chat.id, "single layer")
    await d.author.hang.wait()
    await d.chats.stop(chat.id)
    chat = await d.settle(chat.id)
    assert chat.status == "idle"
    assert d.engine.builds.get(chat.build_ids[-1]).status == "passed"
