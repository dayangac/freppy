import pytest

from freppy.features.plan import hazards
from freppy.features.plan.numbers import amounts, said


def kinds(text):
    return {h.kind for h, _ in hazards.in_words(text)}


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Runs from my car battery", "car"),
        ("USB charger for the camper van in my van", "car"),
        ("plugs into the cigarette lighter", "car"),
        ("a 12 V lead-acid battery", "car"),
        ("switches a 230 V lamp", "mains"),
        ("measures mains current", "mains"),
        ("plugs into the wall socket, 120VAC", "mains"),
        ("charges a single cell LiPo from USB-C", "lithium"),
        ("powered by one 18650", "lithium"),
        ("a Li-ion cell", "lithium"),
        ("drives two little 6 V DC motors", "motor"),
        ("switches a relay", "motor"),
        ("a sensor on 5 m of cable", "cable"),
        ("the cable is 10 metres long", "cable"),
        ("a moisture sensor for the garden, outdoors", "cable"),
    ],
)
def test_a_risky_wish_is_recognised(text, kind):
    assert kind in kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "a remote for my RC car, two buttons",
        "runs from a 5 V mains adapter",
        "no mains voltage, only 5 V",
        "a holder for a CR2032 lithium coin cell",
        "a lithium CR2032",
        "Not bigger than 35 x 25 mm, with a 220 ohm resistor",
        "a 120 mm long board",
        "a card reader with 100 V/m immunity",
        "an SD card and a 5 mm LED",
        "wire pads 2 mm apart",
        "a scart connector for the television",
    ],
)
def test_harmless_words_raise_nothing(text):
    assert kinds(text) == set()


def test_a_question_that_the_words_answer_is_not_asked():
    assert [q.id for q in hazards.asks("charges a LiPo")] == ["lithium"]
    assert hazards.asks("charges a LiPo with its own protection circuit") == []


@pytest.mark.parametrize(
    ("text", "unit", "found"),
    [
        ("3 amps altogether", "A", [3]),
        ("500 mA and 2.5A", "A", [0.5, 2.5]),
        ("Works with 3.3 or 5 volts", "V", [3.3, 5]),
        ("a 12 V input, 3 A", "V", [12]),
        ("2,5 A", "A", [2.5]),
        ("4 Arduinos and 3 valves", "A", []),
        ("4 Arduinos and 3 valves", "V", []),
        ("ATmega328P, A0 to A3", "A", []),
    ],
)
def test_amounts_are_read_with_their_units(text, unit, found):
    assert amounts(text, unit) == pytest.approx(found)


def test_only_the_users_own_words_count_as_said():
    text = "It gives 300 mA for my circuit."
    assert said(0.3, "A", "gives 300 mA", text)
    assert not said(0.3, "A", "300 mA as the user said", text)
    assert not said(0.5, "A", "gives 300 mA", text)
    assert not said(0.3, "A", "", text)


@pytest.mark.parametrize(
    "text",
    ["two 5 V relays with screw terminals", "an ESP32 that switches a 5 V relay", "a triac dimmer",
     "a relay with contacts for 48 V", "switches a relay, runs from 12 V"],
)  # fmt: skip
def test_what_the_contacts_switch_is_asked(text):
    asked = [q for q in hazards.asks(text) if q.id == "switch"]
    assert asked and asked[0].text == "What will the relay switch?" and "30 V" in asked[0].proposal
    assert "What will the relay switch? Low voltage, up to 30 V" in hazards.told_to_model(text)


@pytest.mark.parametrize(
    "text",
    ["Two 5 V relays, each one switches a 12 V garden pump", "a relay for a 230 V lamp", "no relay, a MOSFET",
     "a push button and an LED", "a relay whose contacts carry 24 V"],
)  # fmt: skip
def test_what_the_contacts_switch_is_not_asked(text):
    assert "switch" not in [q.id for q in hazards.asks(text)]


def test_mains_on_a_relay_keeps_its_own_question_and_warning():
    assert [q.id for q in hazards.asks("a relay that switches 230 V")] == ["mains"]
    assert "freppy does not check the distances and insulation it needs" in hazards.SWITCH.warning
    assert "freppy does not check the distances and insulation it needs" in hazards.MAINS.warning
