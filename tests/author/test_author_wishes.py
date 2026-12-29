import author_fakes as f
import pytest

from freppy.author import build, relayout
from freppy.author.build import Severity
from freppy.author.plan import Plan, Wish
from freppy.author.saved import read_plan
from freppy.author.schemas import Rule
from freppy.author.wishes import measured
from freppy.models import Board, Design, Pad, Part, PartShape, Placement
from freppy.review import FakeWorker

SQUARE = [(0, 0), (40, 0), (40, 30), (0, 30)]
NEAR = "Put the LED next to its relay"


def part(ref):
    pads = [Pad(ref=ref, number="1", x=0, y=0, width=2, height=2, shape="rect", layers=["F.Cu"])]
    shape = PartShape(name="x", source="x", pads=pads, courtyard=[(-2, -1), (2, -1), (2, 1), (-2, 1)])
    return {"ref": ref, "value": "", "source": "x", "shape": shape}


def said(places, *rules, unmet="", edge=SQUARE, text=NEAR):
    refs = list(places)
    plan = Plan(title="t", parts=[part(r) for r in refs], wishes=[Wish(text=text, rules=rules, unmet=unmet)])
    parts = [Part(ref=r, placement=Placement(x=x, y=y)) for r, (x, y) in places.items()]
    pads = [part(r)["shape"].pads[0].model_copy(update={"x": x, "y": y}) for r, (x, y) in places.items()]
    [found] = measured(plan, Design(name="t", format="kicad", source="x", parts=parts,
                                    board=Board(outline=[edge], pads=pads)))  # fmt: skip
    return found


def rule(kind, *items, **more):
    return Rule(kind=kind, items=list(items), **more)


def test_next_to_is_met_or_not_by_the_distance_on_the_board():
    near = rule("near", "D1", "K1")
    met = said({"D1": (10, 10), "K1": (15.5, 10)}, near)
    assert met.severity == Severity.info and met.title.startswith("Placement met (D1 to K1 1.5 mm)")
    far = said({"D1": (10, 10), "K1": (32, 10)}, near)
    assert far.severity == Severity.warning
    assert far.title.startswith("Placement not met (D1 to K1 18 mm)") and NEAR in far.title


def test_the_writers_own_number_does_not_loosen_the_wish():
    places = {"D1": (10, 10), "K1": (21, 10)}
    assert "not met (D1 to K1 7 mm)" in said(places, rule("near", "D1", "K1", distance=10)).title
    named = said(places, rule("near", "D1", "K1", distance=10), text="LED within 10 mm of the relay")
    assert "Placement met (D1 to K1 7 mm)" in named.title


def test_one_of_two_far_pins_is_part_of_the_wish():
    both = [rule("near", "C1", "U1"), rule("near", "C1.1", "U1.1")]
    found = said({"C1": (10, 10), "U1": (16.5, 10)}, *both)
    assert found.title.startswith("Placement met in part") and found.severity == Severity.info


@pytest.mark.parametrize(
    ("place", "side", "word"),
    [
        ((3, 10), "left", "met (J1 to the left edge 1 mm)"),
        ((1, 10), "left", "met (J1 reaches 1 mm over the left edge)"),
        ((20, 10), "right", "not met (J1 to the right edge 18 mm)"),
        ((20, 28), "bottom", "met (J1 to the bottom edge 1 mm)"),
        ((20, 12), "top", "not met (J1 to the top edge 11 mm)"),
    ],
)
def test_the_edge_is_measured_on_its_side(place, side, word):
    assert f"Placement {word}:" in said({"J1": place}, rule("edge", "J1", edge=side)).title


def test_a_slanted_edge_is_measured_beside_the_part():
    cut = [(0, 0), (40, 0), (40, 30), (20, 30), (0, 10)]
    near = said({"J1": (12, 18)}, rule("edge", "J1", edge="bottom"), edge=cut)
    assert "J1 to the bottom edge 5 mm" in near.title


def test_apart_row_and_group_are_measured_too():
    places = {"A1": (10, 10), "A2": (16, 10), "A3": (30, 14)}
    assert "not met (A1 to A2 2 mm of 8 mm)" in said(places, rule("apart", "A1", "A2", distance=8)).title
    assert "not met (A1, A2, A3 are 4 mm off one row)" in said(places, rule("row", "A1", "A2", "A3")).title
    assert "not met" in said(places, rule("group", "A1", "A2", "A3")).title
    assert " met (largest gap" in said(places, rule("group", "A1", "A2")).title


def test_a_wish_that_no_rule_stands_for_is_never_called_met():
    bare = said({"A1": (10, 10)})
    assert bare.title.startswith("Placement not measured: ") and bare.is_gap
    half = said({"A1": (10, 10), "A2": (16, 10)}, rule("near", "A1", "A2"), unmet="Tracks are not placed")
    assert half.title.startswith("Placement met in part (A1 to A2 2 mm)")


async def saved_plan():
    saved = []
    await build(f.SPEC_TEXT, f.MACHINE, FakeWorker(f.replies()), toolkit=f.toolkit(), jobs=1,
                on_plan=saved.append)  # fmt: skip
    return saved[-1]


async def test_a_saved_wish_about_an_unknown_part_is_refused():
    data = await saved_plan()
    data["plan"]["wishes"] = [{"text": NEAR, "rules": [f.rule("near", "D1", "K9")]}]
    with pytest.raises(ValueError, match="layout rule"):
        read_plan(data, f.MACHINE)


async def test_an_older_plan_no_longer_states_its_wishes_as_facts():
    data = await saved_plan()
    data["findings"].append({"id": "author.assumption-place-0", "rule": "author.assumption",
                             "severity": "info", "title": f"Placement: {NEAR}", "detail": NEAR})  # fmt: skip
    found = await relayout(data, f.MACHINE, toolkit=f.toolkit(), jobs=1)
    titles = [x.title for x in found[0].findings if NEAR in x.title]
    assert titles == [f"Placement not measured: {NEAR}"]


async def test_every_board_of_a_build_says_what_was_measured():
    layout = f.LAYOUT | {"demands": [
        {"number": 1, "rules": [f.rule("edge", "J1", edge="left")], "unmet": ""},
        {"number": 2, "rules": [f.rule("near", "D1", "U1")], "unmet": ""},
    ]}  # fmt: skip
    spec = f.PLACED | {"functional": [NEAR]}
    saved = []
    worker = FakeWorker(f.replies(spec=spec, layout=layout))
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, toolkit=f.toolkit(), jobs=1, on_plan=saved.append)
    wishes = [x for x in found[0].findings if x.rule == "author.placement-wish"]
    assert [f.LEFT in x.title for x in wishes] == [True, False] and "D1 to U1" in wishes[1].title
    assert not any(NEAR in x.title and x.rule == "author.assumption" for x in found[0].findings)
    assert len(saved[-1]["plan"]["wishes"]) == 2
