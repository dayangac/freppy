from __future__ import annotations

import pytest
from review_helpers import LDO_PAGES, facts_reply, ldo_design, make_pdf, pins_reply

from freppy.models import PinFact
from freppy.review import FakeWorker, gather_facts
from freppy.review.facts import FactsReply, check_reply
from freppy.review.topics import missed, pins_named


def pins(**named: str) -> list[PinFact]:
    return [PinFact(number=n[1:], name=name) for n, name in named.items()]


BUCK = pins(p1="PGND", p2="VIN", p3="EN", p4="AGND", p5="FB", p6="VOS", p7="SW", p8="PG", pEP="PAD")


@pytest.mark.parametrize(
    ("texts", "given", "expected"),
    [
        (["PG pull-up", "Pull up to a voltage below 7 V"], "8", ["8"]),
        (["PG unused", "Connect PG to PGND"], "1", ["8"]),
        (["Output capacitor", "Use 22 uF ceramic"], "6", []),
        (["Input capacitor", "Place 10 uF between VIN and PGND"], "2", ["2"]),
        (["Input capacitor", "Place 10 uF between VIN and PGND"], "4", []),
        (["Supply decoupling", "Show 22 uF, and 0.1 uF on the EN line"], "2", []),
        (["FB and VOS routing", "Keep FB short"], "5", []),
        (["FB and VOS routing", "Keep both short"], "5 6", ["5", "6"]),
        (["Grounding", "Join AGND, PGND and the thermal pad"], "4", []),
        (["Exposed thermal pad", "Connect it to AGND"], "4", ["EP"]),
        (["VINX rating", "Keep under 5 V"], "2", []),
        (["BP capacitor", "Place 1 uF from VIN to ground"], "9", []),
    ],
)
def test_a_demand_belongs_to_the_pin_it_names(texts, given, expected):
    assert pins_named(*texts, BUCK, given.split()) == expected


def test_names_with_several_forms():
    table = pins(p1="PF0-OSC_IN (PF0)", p2="VSS/VSSA", p3="VDD", p4="VDD", p5="IO0")
    assert pins_named("OSC_IN load capacitor", "", table, [""]) == ["1"]
    assert pins_named("VDD decoupling", "", table, ["3"]) == ["3", "4"]
    assert pins_named("GPIO0 strapping", "", table, ["4"]) == ["5"]


def test_unused_pins_share_a_name_but_not_their_demands():
    table = pins(p6="NC", p7="NC", p10="NC", p11="N.C.")
    assert pins_named("NC", "Tie these pins to GND", table, ["10"]) == ["10"]
    assert pins_named("NC", "Leave floating", table, ["6", "7"]) == ["6", "7"]
    assert pins_named("NC", "Tie to GND", table, [""]) == []


def test_opposite_demands_of_unused_pins_stay_apart():
    rows = {"6,7": "6,7 NC Leave floating.", "10,11": "10,11 NC Tie these pins to GND."}
    demands = [
        {"number": n, "name": "NC", "function": "", "requirement": q.split("NC ")[1]}
        | {"page": 1, "quote": q}
        for n, q in rows.items()
    ]
    reply = FactsReply(matches=True, limits=[], requirements=demands)
    table = pins(p6="NC", p7="NC", p10="NC", p11="NC")
    known = {p.number for p in table}
    _, found = check_reply(reply, {1: "\n".join(rows.values())}, known, table, "X", "x.pdf")
    assert [(r.number, r.requirement[:3]) for r in found] == [
        ("6", "Lea"),
        ("7", "Lea"),
        ("10", "Tie"),
        ("11", "Tie"),
    ]


def test_exposed_pad_needs_a_pin_marked_as_pad():
    text = ["Exposed pad", "Connect the exposed thermal pad to GND"]
    assert pins_named(*text, pins(p1="GND", p9="EP"), ["1"]) == ["9"]
    table = pins(p1="GND", p40="GND", p41="GND")
    assert pins_named("EPAD", "Soldering the EPAD to GND is optional", table, ["40"]) == []


def test_only_mentioned_and_uncovered_topics_are_missed():
    pages = {
        1: "Do not route in the Keepout Zone",
        2: "Peripheral Schematics\nVDD33 C1 22 uF C2 0.1uF",
        3: "Keepout zone ........................ 10",
        4: "The antenna keep-out zone is on page 10",
        5: "Plain text",
    }
    found = missed(pages, [1, 2, 3, 5], [])
    assert found == {
        "supply decoupling or input capacitors": [2],
        "antenna keepout zone": [1],
    }
    known = PinFact(number="", name="Antenna", requirement="Leave a keepout zone")
    assert "antenna keepout zone" not in missed(pages, [1, 2], [known])


def scripted(more, tmp_path):
    (tmp_path / "ldo.pdf").write_bytes(make_pdf(LDO_PAGES))
    worker = FakeWorker({"pins:": pins_reply(), "facts:": facts_reply(), "more:": more})
    return ldo_design(str(tmp_path / "b.x")), worker


async def test_the_second_look_is_checked_like_the_first(tmp_path):
    good = {"number": "2", "name": "Output capacitor", "function": "", "page": 3}
    good |= {"requirement": "At least 1 uF ceramic at the output", "quote": LDO_PAGES[2][1]}
    invented = good | {"quote": "Add 47 uF at the output for stability."}
    board, worker = scripted({"requirements": [good, invented, good]}, tmp_path)
    found = (await gather_facts(board, worker, tmp_path / "cache"))["U1"]
    assert [(r.number, r.requirement) for r in found.requirements][:1] == [
        ("", good["requirement"])
    ]
    assert len(found.requirements) == 1
    prompt = worker.calls[-1].prompt
    assert "- output capacitor" in prompt and "- inductor" not in prompt


async def test_a_failed_second_look_is_not_cached(tmp_path):
    board, worker = scripted([], tmp_path)
    assert (await gather_facts(board, worker, tmp_path / "cache"))["U1"].pins
    board, again = scripted({"requirements": []}, tmp_path)
    await gather_facts(board, again, tmp_path / "cache")
    assert again.calls
