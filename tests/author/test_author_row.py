import author_fakes as f
import pytest

from freppy.author.plan import Plan, PlanPart
from freppy.author.schemas import Idea, Rule
from freppy.author.toolkit import Variant, program_data
from freppy.models import Machine, Pad, PartShape


def part(ref, source="Fp:2"):
    pad = Pad(ref="", number="1", x=0, y=0, width=1, height=1, layers=["F.Cu"])
    box = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    return PlanPart(ref=ref, value="x", role="", source=source,
                    shape=PartShape(name=source, pads=[pad], courtyard=box, source=source))  # fmt: skip


def aligned(*rules, other="Fp:2", machine: Machine = f.MACHINE):
    plan = Plan(title="t", parts=[part("D1"), part("D2"), part("D3", other)])
    data = program_data(plan, Idea(name="i", rationale="", rules=list(rules)), Variant(width=30, height=20), machine)
    return [c.get("ordered") for c in data["constraints"] if c["kind"] == "align"]


ROW = Rule(kind="row", items=["D1", "D2", "D3"], must=True)


def test_a_demanded_row_of_equal_parts_keeps_its_order():
    assert aligned(ROW) == [True]


@pytest.mark.parametrize(
    "rules",
    [
        [ROW.model_copy(update={"must": False})],
        [ROW, Rule(kind="edge", items=["D3"], edge="left", must=True)],
    ],
)
def test_a_wish_or_a_row_that_an_edge_may_contradict_does_not(rules):
    assert aligned(*rules) == [False]


def test_unequal_parts_and_a_second_contrary_row_do_not():
    assert aligned(ROW, other="Fp:4") == [False]
    assert aligned(ROW, Rule(kind="row", items=["D3", "D2"], must=True)) == [True, False]
