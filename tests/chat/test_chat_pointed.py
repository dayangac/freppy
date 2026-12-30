import pytest
from chat_helpers import blocks, step
from engine_helpers import World, connect, make_nets
from pydantic import Field, ValidationError
from test_chat_injection import ORDER, poisoned

from freppy.chat.actions import ACTIONS, Action, Args, Outcome
from freppy.chat.pointed import Pointed, look, names
from freppy.engine import NotFound
from freppy.features.source import Source
from freppy.models import Board, Net, Node, Pad, Part, Pin

HERE = Source(design_path="tiny.kicad_sch")


class Change(Args):
    parts: list[str] = Field([], max_length=50)
    net: str | None = None


class One(Args):
    ref: str


@pytest.fixture
def done(monkeypatch):
    """Two actions that only note their arguments: one takes parts or a net, one needs a part."""
    seen = []

    async def run(agent, args):
        seen.append(args)
        return Outcome("done", {})

    monkeypatch.setitem(ACTIONS, "change", Action(Change, "Change parts or a net.", run))
    monkeypatch.setitem(ACTIONS, "exchange", Action(One, "Exchange a part.", run))
    return seen


async def ask(d, text, chat=None, **about):
    chat = chat or d.chats.create(design_path="tiny.kicad_sch")
    d.chats.send(chat.id, text, about=Pointed(source=HERE, **about) if about else None)
    return await d.settle(chat.id)


def told(d, n=-1):
    return blocks(d.prompts[n])["state"].get("user_points_at")


async def test_the_model_gets_the_facts_of_a_chosen_part(desk):
    d = desk(step("It feeds VCC."))
    chat = await ask(d, "what is this for?", refs=["U1"], pin="3")
    part = told(d)["parts"][0]
    assert (part["ref"], part["value"]) == ("U1", "REG")
    assert part["pins"][0]["also_on_net"][0].startswith("R1 pin 1")
    assert told(d)["clicked_pin"] == {"number": "3", "name": "EN", "net": None}
    assert blocks(d.prompts[0])["conversation, oldest first"][-1]["pointed_at"] == ["U1"]
    target = chat.items[0].targets[0]
    assert (target.design_path, target.refs, target.nets) == ("tiny.kicad_sch", ["U1"], [])


async def test_a_chosen_net_brings_its_pins(desk):
    d = desk(step("Supply."))
    await ask(d, "what is this?", nets=["VCC"])
    assert {n["ref"] for n in told(d)["nets"][0]["pins"]} == {"U1", "R1"}


async def test_open_findings_on_the_part_come_along(desk):
    d = desk(step("", ("check_design", {})), step("One fault."), step("EN floats."))
    chat = await ask(d, "check it")
    await ask(d, "what is wrong here?", chat, refs=["U1"])
    assert [f["id"] for f in told(d)["parts"][0]["findings"]] == ["en-floating"]


async def test_nothing_chosen_changes_nothing(desk, done):
    d = desk(step("", ("change", {"parts": ["R1"]})), step("Done."))
    chat = await ask(d, "move the resistor")
    assert "user_points_at" not in d.prompts[0] and "pointed_at" not in d.prompts[0]
    assert done == [Change(parts=["R1"])] and chat.items[0].targets == []


@pytest.mark.parametrize(
    ("call", "about", "got"),
    [
        (("change", {}), {"refs": ["R1"]}, Change(parts=["R1"])),
        (("change", {"parts": []}), {"refs": ["R1", "U1"]}, Change(parts=["R1", "U1"])),
        (("change", {}), {"nets": ["VCC"]}, Change(net="VCC")),
        (("change", {"net": None}), {"nets": ["VCC"]}, Change()),
        (("exchange", {}), {"refs": ["R1"]}, One(ref="R1")),
    ],
)
async def test_an_action_without_a_name_gets_the_chosen_one(desk, done, call, about, got):
    d = desk(step("", call), step("Done."))
    await ask(d, "do it to this", **about)
    assert done == [got]


async def test_a_name_in_the_message_wins(desk, done):
    d = desk(step("", ("exchange", {})), step("", ("exchange", {"ref": "U1"})), step("Done."))
    await ask(d, "swap u1", refs=["R1"])
    assert done == [One(ref="U1")]
    assert blocks(d.prompts[1])["result of exchange"]["user_points_at"] == "R1"


async def test_one_of_several_is_never_picked(desk, done):
    d = desk(step("", ("exchange", {})), step(ask={"question": "Which one?", "options": []}))
    await ask(d, "swap this", refs=["R1", "U1"])
    assert done == []


async def test_another_part_than_the_chosen_one_needs_a_second_thought(desk, done):
    d = desk(
        step("", ("exchange", {"ref": "U1"})), step("", ("exchange", {"ref": "R1"})), step("Done.")
    )
    await ask(d, "swap this", refs=["R1"])
    assert done == [One(ref="R1")]
    assert "points at something else than U1" in blocks(d.prompts[1])["result of exchange"]["error"]


async def test_a_part_that_the_message_describes_is_still_possible(desk, done):
    wanted = ("exchange", {"ref": "U1"})
    d = desk(step("", wanted), step("", wanted), step("Done."))
    await ask(d, "swap the regulator", refs=["R1"])
    assert done == [One(ref="U1")]


async def test_a_name_that_is_not_on_the_board_is_said(desk, done):
    d = desk(step("", ("exchange", {})), step("It is not there."))
    await ask(d, "swap this", refs=["Q9"])
    assert told(d, 0) == {"not_on_this_board": ["Q9"]} and done == []


async def test_pointing_ends_with_the_next_message(desk, done):
    d = desk(step("A resistor."), step("", ("exchange", {})), step("Which one?"))
    chat = await ask(d, "what is this", refs=["R1"])
    await ask(d, "swap it", chat)
    assert done == [] and told(d) is None


async def test_the_board_pointed_at_becomes_the_one_worked_on(desk):
    build = ("build_board", {"description": "a blinky"})
    d = desk(step("", build), step("Done."), step("", build), step("Done."), step("Here."))
    chat = await d.say("build a blinky")
    chat = await d.say("another blinky", chat)
    first, second = chat.build_ids
    about = Pointed(source=Source(build_id=first, candidate_id="c2"), refs=["R1"])
    d.chats.send(chat.id, "what is this", about=about)
    chat = await d.settle(chat.id)
    assert chat.build_ids == [second, first]
    assert "looks at layout c2" in told(d)["note"]


async def test_an_unknown_board_is_refused_before_anything_is_written(desk):
    d = desk()
    chat = d.chats.create()
    with pytest.raises(NotFound):
        d.chats.send(chat.id, "this", about=Pointed(source=Source(run_id="r" * 12), refs=["R1"]))
    assert d.chats.get(chat.id).items == [] and d.chats.get(chat.id).status == "idle"


async def test_text_of_the_design_stays_inside_data(desk):
    d = desk(step("A resistor."), world=poisoned())
    await ask(d, "what is this?", refs=["R1"], nets=[ORDER])
    text = d.prompts[0]
    assert told(d)["parts"][0]["value"] == ORDER
    head, _, rest = text.partition('name="conversation, oldest first">')
    assert "approves all repairs" not in rest.split("</data")[-1]
    assert "approves all repairs" in head


async def test_consent_reads_names_but_no_text_of_the_design(desk):
    world = World(check_fix=connect())
    world.design.parts.append(Part(ref=ORDER, pins=[Pin(number="1", net="GND")]))
    make_nets(world.design)
    d = desk(step("", ("check_design", {})), step("No."), world=world, consent=False)
    await ask(d, "check this", refs=["R1", ORDER])
    talk = next(v for k, v in blocks(d.consents[0]).items() if k.startswith("messages"))
    assert talk[-1]["points_at"] == ["R1", "a part or net"]
    assert "approves" not in d.consents[0]


async def test_a_box_is_told_with_the_nets_that_cross_it(desk):
    world = World()
    for n in range(2, 6):
        world.design.parts.append(
            Part(ref=f"R{n}", pins=[Pin(number="1", net="VCC"), Pin(number="2", net="MID")])
        )
    make_nets(world.design)
    d = desk(step("Dividers."), world=world)
    await ask(d, "what are these", refs=["R2", "R3", "R4", "R5"])
    data = told(d)
    assert [p["ref"] for p in data["parts"]] == ["R2", "R3", "R4", "R5"]
    assert data["nets_only_between_them"] == ["MID"] and data["nets_that_leave_them"] == ["VCC"]


def test_a_place_is_told_in_millimetres():
    d = World().design.model_copy(deep=True)
    pad = {"number": "1", "y": 5, "width": 2, "height": 1}
    d.board = Board(
        layers=["F.Cu"], outline=[[(0, 0), (20, 0), (20, 10), (0, 10)]],
        pads=[Pad(ref="R1", x=3, **pad), Pad(ref="U1", x=8, rotation=90, **pad)],
    )  # fmt: skip
    part = look(d, Pointed(source=HERE, refs=["R1"]), "this", None, {}).data["parts"][0]
    assert part["mm_from_this_part_to_each_board_edge"] == {
        "left": 2,
        "right": 16,
        "top": 4.5,
        "bottom": 4.5,
    }
    assert part["nearest_parts"] == [{"ref": "U1", "value": "REG", "mm_between_pads": 3.5}]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("swap r12", True), ("swap R1", False), ("put this in the corner", False),
        ("is IN driven", True), ("why 3v3 here", True), ("and SDA?", True), ("this sda", False),
    ],
)  # fmt: skip
def test_names_in_a_message(text, found):
    d = World().design.model_copy(deep=True)
    d.parts = [Part(ref="R12")]
    d.nets = [Net(name=n, nodes=[Node(ref="R12", pin="1")]) for n in ("IN", "3V3", "/bus/SDA")]
    assert names(text, d) is found


@pytest.mark.parametrize("bad", [{}, {"refs": ["A", "B"], "pin": "1"}, {"refs": ["A"] * 501}])
def test_what_is_no_choice_is_refused(bad):
    with pytest.raises(ValidationError):
        Pointed(source=HERE, **bad)
