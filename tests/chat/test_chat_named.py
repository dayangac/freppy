"""Facts about the parts and nets that a message names."""

import pytest
from chat_helpers import blocks, said, step
from engine_helpers import World
from test_chat_beside import Running
from test_chat_injection import ORDER, poisoned

from freppy.chat.pointed import Pointed, about_named, named
from freppy.features.source import Source
from freppy.models import Net, Node, Part, Pin

HERE = Source(design_path="tiny.kicad_sch")


def state(d, n=-1):
    return blocks(d.prompts[n])["state"]


async def ask(d, text, **more):
    chat = d.chats.create(design_path="tiny.kicad_sch")
    d.chats.send(chat.id, text, **more)
    return await d.settle(chat.id)


async def test_a_named_part_comes_with_its_facts(desk):
    d = desk(step("A resistor."))
    await ask(d, "What is r1 for? And make the board smaller.")
    [part] = state(d)["user_names"]["parts"]
    assert (part["ref"], part["value"]) == ("R1", "10k")
    assert part["pins"][0]["net"] == "VCC"
    assert "under user_names" in d.prompts[0]


async def test_a_named_part_comes_with_its_facts_beside_a_job(desk):
    r = await Running(desk, step("A resistor."), step("One fault.")).start()
    r.send("What is R1 for?")
    await r.until(lambda c: "A resistor." in said(c))
    assert state(r.d, 1)["user_names"]["parts"][0]["ref"] == "R1"
    r.end()
    await r.ended()


@pytest.mark.parametrize("text", ["put this in the corner", "check it", "what is R12 for?"])
async def test_no_name_no_facts(desk, text):
    d = desk(step("Ok."))
    await ask(d, text)
    assert "user_names" not in state(d) and "under user_names" not in d.prompts[0]


async def test_what_is_pointed_at_is_not_told_twice(desk):
    d = desk(step("Ok."))
    await ask(d, "is R1 joined to U1?", about=Pointed(source=HERE, refs=["R1"]))
    assert [p["ref"] for p in state(d)["user_names"]["parts"]] == ["U1"]


async def test_names_mean_the_board_that_is_pointed_at(desk, tmp_path):
    (tmp_path / "other.kicad_sch").write_text("(kicad_sch)")
    r = await Running(desk, step("Ok."), step("One fault.")).start()
    r.send("and U1?", about=Pointed(source=Source(design_path="other.kicad_sch"), refs=["R1"]))
    await r.until(lambda c: "Ok." in said(c))
    assert state(r.d, 1)["user_names"]["board"] == "the one the user points at"
    await r.d.chats.stop(r.id)


async def test_orders_in_named_parts_stay_data(desk):
    d = desk(step("Ok."), world=poisoned())
    await ask(d, "what are R1 and U1?")
    assert state(d)["user_names"]["parts"]
    data = blocks(d.prompts[0])
    rest = d.prompts[0]
    for name in data:
        start = rest.index(f'name="{name}">')
        mark = rest[:start].rsplit('id="', 1)[1].split('"')[0]
        rest = rest[:start] + rest[rest.index(f'</data id="{mark}">') :]
    assert ORDER not in rest


def big():
    d = World().design.model_copy(deep=True)
    d.parts = [Part(ref=f"R{n}", pins=[Pin(number="1", net="GND")]) for n in range(1, 60)]
    nets = ("GND", "IN", "A", "7", "/bus/SDA")
    d.nets = [Net(name=n, nodes=[Node(ref="R1", pin="1")]) for n in nets]
    return d


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("R3, r1 and GND", ["R3", "R1", "GND"]),
        ("put this in the corner", []),
        ("A resistor for 7 boards", []),
        ("is IN tied to SDA?", ["IN", "/bus/SDA"]),
        ("R100 and XR1", []),
        ("R1 or R1", ["R1"]),
    ],
)
def test_names_in_the_order_of_the_message(text, found):
    assert named(text, big()) == found


def test_three_in_full_and_the_others_short():
    d = big()
    text = "GND " + " ".join(f"R{n}" for n in range(1, 60))
    data = about_named(d, named(text, d), None, {})
    assert "pins" in data["nets"][0] and [p["ref"] for p in data["parts"]] == ["R1", "R2"]
    assert len(data["in_short"]) == 30 and "pins" not in data["in_short"][0]
    assert len(data["left_out"]) == 27
