import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.circuit import _stand_in
from freppy.author.schemas import PartNeed
from freppy.author.toolkit import Toolkit
from freppy.machine import get_machine
from freppy.review import FakeWorker

GOOD = ["U1", "C1", "R1", "D1"]


async def go(worker, tools=None):
    return await build(f.SPEC_TEXT, f.MACHINE, worker, toolkit=tools or f.toolkit(), jobs=1)


def asked(worker):
    return [c.prompt for c in worker.calls if c.label == "author.parts"]


def spec(ref="J1", role="Conn2", query="SS-12D00"):
    return f.SPEC | {"parts": [*f.SPEC["parts"][:4], f.need(ref, query, role)]}


def refusal(ref="J1", reason="SS-12D00 is not in the list", **more):
    pick = {"ref": ref, "symbol": -1, "footprint": -1, "reason": reason, "symbol_queries": [],
            "footprint_queries": [], **more}  # fmt: skip
    return {"picks": [pick]}


async def test_a_refused_part_is_tried_again_with_the_reason_and_a_wider_search():
    first = {"picks": [*f.picks(GOOD)["picks"], *refusal()["picks"]]}
    worker = FakeWorker(f.replies(spec=spec(), parts=[first, f.picks(["J1"])]))
    found = await go(worker)
    assert found[0].legal
    second = asked(worker)[1]
    assert "SS-12D00 is not in the list" in second and "0: Conn2" in second and '"ref":"U1"' not in second


async def test_a_part_that_keeps_failing_its_check_gets_a_wider_search_too():
    wrong = {"picks": [*f.picks(GOOD)["picks"], f.picks(["J1"])["picks"][0] | {"symbol": 9}]}
    worker = FakeWorker(f.replies(spec=spec(), parts=[wrong, wrong, wrong, f.picks(["J1"])]))
    found = await go(worker)
    assert found[0].legal
    assert "symbol 9 is not in the list" in asked(worker)[3] and '"ref":"U1"' not in asked(worker)[3]


async def test_a_switch_that_nobody_finds_becomes_a_pin_header(monkeypatch):
    monkeypatch.setattr("freppy.author.circuit.STAND_IN", {2: ("Lib:Conn2", "Fp:2"), 3: ("Lib:Conn2", "Fp:2")})
    first = {"picks": [*f.picks(GOOD)["picks"], *refusal("SW1")["picks"]]}
    nets = {n: [p.replace("J1", "SW1") for p in pins] for n, pins in f.NETS.items()}
    worker = FakeWorker(f.replies(
        spec=spec("SW1", "slide switch"), parts=[first, refusal("SW1"), refusal("SW1")],
        netlist=f.netlist(nets),
    ))  # fmt: skip
    found = await go(worker)
    [said] = [x for x in found[0].findings if x.rule == "author.stand-in"]
    assert found[0].legal and said.severity == "warning" and "SW1" in said.title


async def test_another_part_that_nobody_finds_still_stops_with_the_reason():
    first = {"picks": [*f.picks(GOOD)["picks"], *refusal()["picks"]]}
    worker = FakeWorker(f.replies(spec=spec(), parts=[first, refusal(), refusal()]))
    found = await go(worker)
    assert not found[0].legal
    assert any("SS-12D00 is not in the list" in x.detail for x in found[0].findings)


async def test_a_worker_that_does_not_answer_is_not_asked_again():
    worker = FakeWorker(f.replies(parts={"picks": "no"}))
    found = await go(worker)
    assert not found[0].legal and len(asked(worker)) == 3


@pytest.mark.parametrize(("role", "pins"), [("on/off slide switch", 3), ("reset push button", 2)])
def test_the_real_library_has_the_headers(role, pins):
    need = PartNeed(ref="SW1", role=role, value="SS-12D00", symbol_queries=["x"], footprint_queries=[])
    part = _stand_in(Toolkit(), get_machine("jlcpcb-2layer"), need)
    assert len(part.numbers) == pins and part.stand_in
