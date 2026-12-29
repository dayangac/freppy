import asyncio

import pytest
from engine_helpers import World, claim, connect, design, floating, set_value

from freppy.interfaces import WorkerError
from freppy.models import Cite, EditOp, FindingStatus, Fix, Location

DESIGN_ONLY = [Cite(source="design", quote="R1: 10k")]


class Judge(World):
    """The verifier gives `answer` on the original board and is content with 100k."""

    def __init__(self, answer=None, **kw):
        given = {"design": design(en="VCC"), "claims": [claim()], "proposals": [set_value("100k")]}
        super().__init__(**(given | kw))
        self.answer = {"proof": "datasheet", "verdict": "Page 7 says so."} | (answer or {})
        self.seen = []

    async def verify(self, d, facts, findings, worker):
        if worker is None or d.part("R1").value == "100k":
            return await super().verify(d, facts, findings, worker)
        self.seen.append([f.id for f in findings])
        for f in findings:
            await worker.run("", {}, label=f"verify {f.id}")
        return [f.model_copy(update=self.answer) for f in findings]


def verifier_calls(world):
    return [c for c in world.worker.calls if c.startswith("verify")]


async def test_a_check_run_never_asks_the_verifier(bench):
    world = World(
        design=design(en="VCC"),
        claims=[claim(), claim("m2").model_copy(update={"evidence": DESIGN_ONLY})],
    )
    engine, run = await bench.run(world, repair=False)
    assert verifier_calls(world) == []
    assert {f.id: f.proof for f in run.findings} == {"m1": "datasheet", "m2": "model"}
    assert (run.status, run.error, run.stages["verify"]) == ("failed", None, "passed")
    text = engine.report(run.id)
    assert "1 of 2 claims quotes a datasheet, 1 rests on the model alone" in text
    assert "Not verified" not in text and "INCOMPLETE" not in text


async def test_an_empty_budget_does_not_leave_claims_unverified(bench):
    world = World(design=design(en="VCC"), claims=[claim()])
    world.worker.prices = {"review": 9}
    _, run = await bench.run(world, repair=False, max_cost_usd=5)
    assert (run.status, run.error, run.stages["verify"]) == ("failed", None, "passed")
    assert not run.findings[0].verdict.startswith("Not verified")


async def test_agreement_with_a_check_stays_the_better_proof(bench):
    same = claim(title="EN has no level").model_copy(
        update={"rule": "review.en-floating", "locations": [Location(ref="U1", pin="3")]}
    )
    _, run = await bench.run(World(claims=[same]), repair=False)
    assert {f.id: f.proof for f in run.findings} == {"en-floating": "code", "m1": "code"}


async def test_the_question_shows_the_quote_and_the_page_and_costs_no_call(bench, until):
    world = Judge()
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    assert verifier_calls(world) == []
    asked = next(e for e in engine.events(run.id) if e.type == "approval_requested")
    shown = asked.data["fix"]["summary"]
    assert 'reg.pdf p. 7: "use 100k"' in shown
    assert "nobody has checked whether the quote supports the claim" in shown
    engine.approve(run.id, "m1")
    run = await engine.wait(run.id)
    assert (run.status, run.repairs[0].outcome) == ("passed", "accepted")
    assert world.seen == []


async def test_unasked_a_quote_needs_the_verifier_once_before_the_repair(bench):
    world = Judge()
    _, run = await bench.run(world)
    assert (run.status, run.repairs[0].outcome) == ("passed", "accepted")
    assert world.seen == [["m1"]]
    # Once before the repair and once on the repaired copy.
    assert len(verifier_calls(world)) == 2


async def test_a_second_attempt_does_not_ask_again(bench):
    world = Judge(proposals=[set_value("22k"), set_value("100k")])
    world.confirm = lambda d, f: d.part("R1").value != "100k"
    real = world.verify

    async def verify(d, facts, findings, worker):
        if d.part("R1").value == "22k":
            return [f.model_copy(update={"verdict": "still wrong"}) for f in findings]
        return await real(d, facts, findings, worker)

    world.verify = verify
    _, run = await bench.run(world, max_repair_rounds=2)
    assert [a.outcome for a in run.repairs] == ["rolled_back", "accepted"]
    assert world.seen == [["m1"]]


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ({"status": FindingStatus.dismissed, "proof": "model"}, "refuted"),
        ({"proof": "model"}, "did not confirm"),
        ({"proof": "model", "detail": "unverified"}, "gave no answer"),
    ],
    ids=["refuted", "undecided", "failed"],
)
async def test_unasked_an_unconfirmed_quote_waits_for_a_person(bench, answer, why):
    world = Judge(answer)
    engine, run = await bench.run(world)
    (attempt,) = run.repairs
    assert (attempt.outcome, attempt.fix) == ("needs_human", set_value("100k"))
    assert why in attempt.reason and "Page 7 says so." in attempt.reason
    assert (run.status, run.findings[0].status) == ("failed", "open")
    assert len(world.seen) == 1
    with pytest.raises(LookupError):
        engine.design(run.id, "repaired")


async def test_unasked_a_call_that_breaks_or_is_missing_waits_for_a_person(bench):
    broken = Judge()
    broken.worker.fail = {"verify m1"}
    _, run = await bench.run(broken)
    assert run.repairs[0].outcome == "needs_human"
    assert "verify m1 broke" in run.repairs[0].reason

    class Mute(Judge):
        async def verify(self, d, facts, findings, worker):
            return [] if worker else await super().verify(d, facts, findings, worker)

    _, run = await bench.run(Mute())
    assert run.repairs[0].outcome == "needs_human"


@pytest.mark.parametrize("swallowed", [True, False])
async def test_unasked_without_budget_the_repair_waits_for_a_person(bench, swallowed):
    class Poor(Judge):
        async def verify(self, d, facts, findings, worker):
            try:
                return await super().verify(d, facts, findings, worker)
            except WorkerError:
                if not swallowed:
                    raise
                return [f.model_copy(update={"detail": "unverified"}) for f in findings]

    world = Poor()
    world.worker.prices = {"fix": 5}
    _, run = await bench.run(world, max_cost_usd=5)
    assert run.repairs[0].outcome == "needs_human"
    assert "budget" in run.repairs[0].reason
    assert verifier_calls(world) == []


async def test_unasked_the_word_of_the_model_costs_no_call(bench):
    world = Judge(claims=[claim().model_copy(update={"evidence": DESIGN_ONLY})])
    _, run = await bench.run(world)
    assert run.repairs[0].outcome == "needs_human"
    assert "only the model says so" in run.repairs[0].reason
    assert verifier_calls(world) == []


async def test_a_removal_that_needs_a_person_anyway_costs_no_call(bench):
    gone = Fix(summary="Drop R1", edits=[EditOp(op="remove_part", ref="R1")])
    world = Judge(claims=[claim(fix=gone)])
    _, run = await bench.run(world)
    assert run.repairs[0].outcome == "needs_human"
    assert verifier_calls(world) == []


async def test_a_person_asked_later_hears_what_the_verifier_said(bench, until):
    world = Judge({"status": FindingStatus.dismissed, "proof": "model"})
    engine, run = await bench.run(world)
    engine.start(run.id, run.config.model_copy(update={"require_approval": True}))
    await until(lambda: engine.get(run.id).status == "waiting")
    asked = next(e for e in engine.events(run.id) if e.type == "approval_requested")
    shown = asked.data["fix"]["summary"]
    assert "the verifier refuted the claim: Page 7 says so." in shown
    assert "nobody has checked" not in shown
    assert 'reg.pdf p. 7: "use 100k"' in shown
    assert len(world.seen) == 1
    engine.approve(run.id, "m1")
    await engine.wait(run.id)


async def test_a_claim_dismissed_while_the_verifier_reads_stays_dismissed(bench, until):
    world = Judge()
    world.worker.block["verify m1"] = asyncio.Event()
    engine = bench.engine(world)
    config = {"require_approval": False}
    run = engine.create_run("tiny.kicad_sch")
    engine.start(run.id, run.config.model_copy(update=config))
    await until(lambda: "verify m1" in world.worker.calls)
    engine.dismiss(run.id, "m1", "R1 is right")
    world.worker.block["verify m1"].set()
    run = await engine.wait(run.id)
    assert run.findings[0].status == "dismissed"
    assert run.repairs[0].outcome == "rejected"


@pytest.mark.parametrize(("asked", "grows"), [(False, False), (True, True)])
async def test_only_code_proof_may_ride_along_unasked(bench, until, asked, grows):
    near = claim("m1", title="Tie R1 elsewhere").model_copy(
        update={"locations": [Location(ref="U1", pin="3")]}
    )
    world = World(claims=[near], proposals=[connect()], confirm=lambda d, f: True)
    engine = bench.engine(world)
    run = engine.create_run("tiny.kicad_sch")
    config = {"require_approval": asked, "max_repair_rounds": 1}
    engine.start(run.id, run.config.model_copy(update=config))
    await until(lambda: any(f.id == "en-floating" for f in world.asked))
    about = next(f for f in world.asked if f.id == "en-floating")
    assert ("Tie R1 elsewhere" in about.detail) == grows
    if asked:
        await engine.cancel(run.id)
    else:
        await engine.wait(run.id)


async def test_a_code_finding_still_rides_along_unasked(bench):
    late = floating().model_copy(update={"id": "late", "rule": "late", "title": "EN too high"})
    world = World(proposals=[connect()], extra_checks=lambda d: [late])
    await bench.run(world, max_repair_rounds=1)
    others = {"en-floating": "EN too high", "late": "EN floats"}
    assert others[world.asked[0].id] in world.asked[0].detail
