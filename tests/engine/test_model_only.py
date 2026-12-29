import pytest
from engine_helpers import World, claim, connect, design, floating, make_nets, set_value

from freppy.engine.findings import normalise
from freppy.engine.report import headline
from freppy.models import Cite, Design, EditOp, Finding, Fix, Location, Part, Pin, Run, RunConfig

WORDS = "Only the model says so"


def radio():
    """C1 joins DBYP to the supply, as page 18 of the Si4735 datasheet draws it."""
    parts = [
        Part(ref="U2", value="Si4735", pins=[
            Pin(number="13", name="GND", net="GND"), Pin(number="21", name="VA", net="+3.3V"),
            Pin(number="22", name="DBYP", net="DBYP")]),
        Part(ref="C1", value="0.1uF", pins=[
            Pin(number="1", net="+3.3V"), Pin(number="2", net="DBYP")]),
    ]  # fmt: skip
    return make_nets(Design(name="radio", format="kicad", source="x", parts=parts))


def dbyp(**kw):
    return Finding(**{
        "id": "c1", "rule": "review.decoupling", "severity": "error", "origin": "review",
        "title": "Si4735 DBYP bypass capacitor is tied to +3.3V instead of GND",
        "detail": "C1 must go to ground.", "confidence": 0.88,
        "locations": [Location(ref="C1", pin="1", net="+3.3V")],
        "evidence": [Cite(source="design", quote="C1.1 -> +3.3V")],
    } | kw)  # fmt: skip


TO_GND = Fix(summary="Move C1", edits=[EditOp(op="connect", ref="C1", pin="1", net="GND")])


class Radio(World):
    """The verifier confirms from memory, and is content once C1 goes to ground."""

    def __init__(self, **kw):
        super().__init__(**({"design": radio(), "claims": [dbyp()], "proposals": [TO_GND]} | kw))
        self.confirm = lambda d, f: d.part("C1").pin("1").net != "GND"
        self.proof = "model"


async def test_yes_does_not_apply_a_repair_that_only_the_model_wants(bench):
    engine, run = await bench.run(Radio())
    assert [(a.finding_id, a.outcome) for a in run.repairs] == [("c1", "needs_human")]
    assert run.repairs[0].fix == TO_GND
    assert (run.status, run.findings[0].status, run.findings[0].proof) == ("failed", "open", "model")
    with pytest.raises(LookupError):
        engine.design(run.id, "repaired")
    text = engine.report(run.id)
    line = next(x for x in text.splitlines() if x.startswith("`c1`"))
    assert WORDS in line
    assert "Needs your decision: only the model says so" in text


async def test_the_user_can_approve_that_very_repair(bench, until):
    engine = bench.engine(Radio())
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    asked = next(e for e in engine.events(run.id) if e.type == "approval_requested")
    assert asked.data["fix"]["summary"].startswith("CAUTION, only the model says so")
    engine.approve(run.id, "c1")
    run = await engine.wait(run.id)
    assert (run.status, run.repairs[0].outcome) == ("passed", "accepted")


async def test_a_quote_found_in_the_datasheet_allows_the_repair(bench):
    page = [Cite(source="si4735.pdf", page=18, quote="C1 GND")]
    world = Radio(claims=[dbyp(evidence=page)])
    world.proof = "datasheet"
    _, run = await bench.run(world)
    assert (run.repairs[0].outcome, run.findings[0].proof) == ("accepted", "datasheet")


@pytest.mark.parametrize("claimed", ["datasheet", "code"])
async def test_proof_without_a_page_or_a_check_does_not_count(bench, claimed):
    world = Radio(claims=[dbyp(proof=claimed)])
    world.proof = claimed
    _, run = await bench.run(world)
    assert (run.repairs[0].outcome, run.findings[0].proof) == ("needs_human", "model")


async def test_a_check_on_the_same_pins_is_proof(bench):
    same = claim("m1", title="EN has no level").model_copy(
        update={"rule": "review.en-floating", "locations": [Location(ref="U1", pin="3")]}
    )
    _, run = await bench.run(World(claims=[same]), repair=False)
    assert {f.id: f.proof for f in run.findings} == {"en-floating": "code", "m1": "code"}


async def test_a_model_claim_cannot_ride_along_with_a_proven_finding(bench):
    near = dbyp(id="m1", title="Tie R1 elsewhere", locations=[Location(ref="U1", pin="3")])
    world = World(claims=[near], proposals=[connect()], confirm=lambda d, f: True)
    world.proof = "model"
    await bench.run(world, max_repair_rounds=1)
    about = [f for f in world.asked if f.id == "en-floating"]
    assert about and "Tie R1 elsewhere" not in about[0].detail


def test_no_producer_can_choose_its_own_proof():
    sly = claim().model_copy(update={"proof": "code"})
    assert normalise([sly], "review")[0].proof == "model"
    assert normalise([floating().model_copy(update={"proof": "model"})], "check")[0].proof == "code"


async def test_a_repair_with_a_warning_keeps_both_reasons(bench):
    gone = Fix(summary="Drop C1", edits=[EditOp(op="remove_part", ref="C1")])
    _, run = await bench.run(Radio(proposals=[gone, set_value("1")]))
    assert "only the model says so" in run.repairs[0].reason
    assert "only removes parts" in run.repairs[0].reason


async def test_an_unproven_claim_is_no_error_of_the_run(bench):
    world = Radio(claims=[dbyp(), dbyp(id="c2", title="Another", severity="warning")])
    engine, run = await bench.run(world, repair=False)
    assert (run.status, run.error, run.stages["verify"]) == ("failed", None, "passed")
    text = engine.report(run.id)
    assert "0 of 2 claims quote a datasheet, 2 rest on the model alone" in text
    assert ": 2 faults remain, and only the model says so**" in text
    assert "Not verified" not in text


async def test_a_proven_claim_is_not_counted_as_unproven(bench):
    engine, run = await bench.run(World(design=design(en="VCC"), claims=[claim()]), repair=False)
    text = engine.report(run.id)
    assert "1 of 1 claim quotes a datasheet" in text and "only the model says so" not in text


@pytest.mark.parametrize(
    ("proofs", "tail"),
    [
        (["code"], ": 1 fault remains"),
        (["model"], ": 1 fault remains, and only the model says so"),
        (["code", "model"], ": 2 faults remain, 1 of them only the model says so"),
        (["code", "model", "model"], ": 3 faults remain, 2 of them only the model says so"),
    ],
)
@pytest.mark.parametrize("status", ["failed", "error"])
def test_headline_separates_what_is_proven(proofs, tail, status):
    found = [
        dbyp(id=f"f{i}", rule=f"review.r{i}", proof=p, locations=[Location(ref=f"U{i}")])
        for i, p in enumerate(proofs)
    ]
    done = dbyp(id="done", status="dismissed")
    run = Run(id="x", design_path="x", config=RunConfig(), created=0, status=status,
              findings=[*found, done])  # fmt: skip
    assert headline(run).endswith(f"(standard check){tail}")
