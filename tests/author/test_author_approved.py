import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.circuit import with_supplies
from freppy.author.plan import Plan
from freppy.author.schemas import Supply
from freppy.review import FakeWorker


async def go(approved, **changes):
    worker, plans = FakeWorker(f.replies(**changes)), []
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, jobs=0, toolkit=f.toolkit(),
                        approved=approved, on_plan=plans.append)  # fmt: skip
    return found, [c.label for c in worker.calls], plans


async def test_an_approved_first_step_is_not_asked_for_again():
    found, asked, plans = await go({"spec": f.SPEC | {"title": "as approved"}})
    assert found[0].legal and "author.spec" not in asked
    assert plans[0]["plan"]["title"] == "as approved"


async def test_without_an_approved_step_the_model_is_asked():
    assert "author.spec" in (await go(None))[1]


async def test_a_step_that_is_not_valid_is_refused_before_any_call():
    with pytest.raises(ValueError, match="spec"):
        await go({"supplies": []})


async def test_parts_named_twice_stop_the_build():
    twice = f.SPEC | {"parts": [*f.SPEC["parts"], f.SPEC["parts"][0]]}
    found, asked, _ = await go({"spec": twice})
    assert not found[0].legal and not asked
    assert "approved plan" in found[0].findings[0].title


def plan(**more):
    nets = {"VM": [("J1", "1"), ("U1", "1")], "3V3": [("U1", "2")], "GND": [("J1", "2")]}
    return Plan(title="t", parts=[], nets=nets, **more)


@pytest.mark.parametrize(
    ("supply", "amps"),
    [
        (Supply(refs=["J1"], amps=2), {"VM": 2, "GND": 2}),
        (Supply(refs=["U1"], volts=3.3, amps=0.5), {"3V3": 0.5}),
        (Supply(refs=["U1"], amps=0.5), {}),
        (Supply(refs=["X9"], amps=0.5), {}),
    ],
)
def test_an_approved_current_reaches_its_net_or_is_reported(supply, amps):
    done, lost = with_supplies(plan(), [supply])
    assert done.currents == amps
    assert [x.rule for x in lost] == ([] if amps else ["author.supply-not-found"])


def test_an_approved_current_never_lowers_a_larger_one():
    assert with_supplies(plan(currents={"VM": 3}), [Supply(refs=["J1"], amps=2)])[0].currents == {"VM": 3, "GND": 2}
