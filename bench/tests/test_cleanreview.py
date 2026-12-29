from types import SimpleNamespace

from bench.cleanreview import Entry, problems, uncovered
from freppy.models import Design, Part, Pin

DESIGN = Design(
    name="d",
    format="kicad",
    source="s",
    parts=[
        Part(ref="U1", pins=[Pin(number="1", name="EN", net="VCC"), Pin(number="2", net=None)]),
        Part(ref="U2", dnp=True),
        Part(ref="Q1"),
        Part(ref="R1"),
    ],
)
CASE = SimpleNamespace(id="c")


def entry(**more):
    base = {"case": "c", "ref": "U1", "pins": {"1": "VCC", "2": None}, "sheet": "a", "page": 3}
    return Entry(**(base | {"quote": "Tie EN to VIN", "verdict": "right"} | more))


def test_quote_must_be_on_the_cited_page():
    text = {2: "Tie EN  to\nVIN.", 3: "other"}
    assert problems(entry(page=2), CASE, DESIGN, text) == []
    assert "page 3" in problems(entry(), CASE, DESIGN, text)[0]
    assert problems(entry(quote=""), CASE, DESIGN, text)


def test_pin_must_be_on_the_stated_net():
    found = problems(entry(pins={"1": "GND"}, figure="1 is EN", quote=""), CASE, DESIGN, {})
    assert found == ["c U1.1 is not on GND"]


def test_every_fitted_active_part_needs_an_entry():
    assert uncovered(DESIGN, [entry()]) == ["Q1"]


def test_a_crystal_named_like_a_transistor_can_be_marked_not_active():
    odd = Entry(case="c", ref="Q1", verdict="not_active", note="crystal")
    assert uncovered(DESIGN, [entry(), odd]) == []
