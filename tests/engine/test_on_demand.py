import pytest
from engine_helpers import World, claim, connect, design, floating

from freppy.engine.findings import tally
from freppy.engine.report import headline
from freppy.engine.stages import open_questions
from freppy.models import Cite, Location, Run, RunConfig


def about_en(id_="m1", severity="error", pin="3", **kw):
    """A model claim about the fault that the code check of the fake world finds."""
    places = [Location(ref="U1", pin=pin)]
    found = claim(id_, severity=severity, title="EN has no level", **kw)
    return found.model_copy(update={"rule": "review.en-floating", "locations": places})


def unsourced(finding):
    return finding.model_copy(update={"evidence": [Cite(source="design", quote="R1: 10k")]})


def test_a_datasheet_is_only_read_if_it_can_change_a_finding():
    sure, unsure = floating(), floating().model_copy(update={"id": "unsure", "confidence": 0.7})
    asked = [
        unsourced(claim("asked")),
        claim("has-its-own-page"),
        unsourced(claim("only-a-note", severity="info")),
        unsourced(claim("settled")).model_copy(update={"status": "dismissed"}),
        unsourced(about_en("found-by-a-check-too")),
    ]
    native = floating().model_copy(update={"id": "erc", "origin": "native", "confidence": 0.5})
    found = open_questions([sure, unsure, native, *asked])
    assert [f.id for f in found] == ["unsure", "asked"]


async def test_model_is_not_asked_about_a_claim_that_a_check_confirms(bench):
    world = World(claims=[about_en(), claim("m2")])
    engine, run = await bench.run(world, repair=False)
    assert [c for c in world.worker.calls if c.startswith("verify")] == ["verify m2"]
    by_id = {f.id: f for f in run.findings}
    for one in ("m1", "en-floating"):
        assert by_id[one].status == "open"
        assert by_id[one].verdict.startswith("Both agree")
    assert run.faults[0] == ["en-floating", "m1"]
    text = engine.report(run.id)
    assert "- Both agree: a code check and the model review" in text
    assert "1 claim confirmed by code checks, 1 of 1 claim stand" in text


@pytest.mark.parametrize(
    "other",
    [
        about_en(pin="1"),
        about_en().model_copy(update={"rule": "review.other"}),
        about_en().model_copy(update={"locations": [Location(ref="U1")]}),
    ],
    ids=["other pin", "other fault", "no pin"],
)
async def test_a_claim_that_no_check_confirms_goes_to_the_model(bench, other):
    world = World(claims=[other])
    await bench.run(world, repair=False)
    assert "verify m1" in world.worker.calls


async def test_a_milder_check_does_not_confirm_a_severe_claim(bench):
    world = World(design=design(en="VCC"), claims=[about_en()])
    world.extra_checks = lambda d: [floating(severity="warning")]
    await bench.run(world, repair=False)
    assert "verify m1" in world.worker.calls


async def test_agreement_is_free_so_it_survives_an_empty_budget(bench):
    world = World(claims=[about_en()])
    world.worker.prices = {"review": 9}
    _, run = await bench.run(world, repair=False, max_cost_usd=5)
    assert run.stages["verify"] == "passed"
    assert (run.status, run.error) == ("failed", None)


async def test_each_stage_shows_its_cost_and_its_findings(bench):
    world = World(claims=[about_en(), claim("m2")], confirm=lambda d, f: False)
    world.worker.prices = {"review": 0.5, "facts": 0.25, "verify": 0.125}
    engine, run = await bench.run(world, repair=False)
    cost = {stage: r.usage.cost_usd for stage, r in run.results.items() if r.usage.calls}
    assert cost == {"review": 0.5, "facts": 0.25, "verify": 0.125}
    assert sum(r.usage.cost_usd for r in run.results.values()) == run.usage.cost_usd
    assert run.results["review"].added == ["m1", "m2"]
    assert run.results["checks"].added == ["en-floating"]
    assert not run.results["facts"].added and not run.results["facts"].changed
    assert set(run.results["verify"].changed) == {"m1", "m2", "en-floating"}

    engine.start(run.id)
    again = await engine.wait(run.id)
    assert again.usage == run.usage
    for stage in ("review", "facts", "checks", "verify"):
        assert again.results[stage] == run.results[stage]


async def test_what_only_the_datasheet_shows_counts_for_the_facts(bench):
    class Informed(World):
        def run_checks(self, d, facts):
            late = floating().model_copy(update={"id": "late", "title": "VCC too high"})
            return [late] if facts else super().run_checks(d, facts)

    _, run = await bench.run(Informed(), repair=False)
    assert run.results["checks"].added == ["en-floating"]
    assert run.results["facts"].added == ["late"]
    assert run.results["facts"].changed == ["en-floating"]


async def test_a_failed_stage_still_shows_what_it_cost(bench):
    class Breaks(World):
        async def review(self, d, facts, worker):
            await super().review(d, facts, worker)
            raise RuntimeError("bad reply")

    world = Breaks()
    world.worker.prices = {"review": 0.5}
    _, run = await bench.run(world, repair=False)
    assert run.results["review"].usage.cost_usd == 0.5


async def test_a_deep_check_of_the_same_run_pays_only_for_the_facts(bench):
    world = World(claims=[claim("m1")])
    engine, run = await bench.run(world, repair=False)
    engine.start(run.id, run.config.model_copy(update={"deep": True}))
    await engine.wait(run.id)
    calls = world.worker.calls
    assert (calls.count("review"), calls.count("facts")) == (1, 2)


async def test_faults_are_counted_once_and_the_same_everywhere(bench):
    world = World(claims=[about_en(), claim("m2", severity="warning")], proposals=[connect()])
    world.confirm = lambda d, f: f.id == "m2" or d.part("U1").pin("3").net is None
    engine, run = await bench.run(world, repair=False)
    assert tally(run.findings) == (1, 1, 0)
    text = engine.report(run.id)
    assert "- Faults: 1 error and 1 warning unresolved" in text
    assert "### Errors: 1 unresolved" in text
    engine, run = await bench.run(world)
    assert tally(run.findings) == (0, 1, 1)
    assert "- Faults: 0 errors and 1 warning unresolved, 1 repaired on a copy" in engine.report(
        run.id
    )
    assert "### Errors: 1 fixed" in engine.report(run.id)


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({}, "PASSED (standard check): no faults found"),
        ({"config": RunConfig(deep=True)}, "PASSED (deep check): no faults found"),
        (
            {"unchecked_parts": list("ABCDEFGHI")},
            "PASSED (standard check), BUT 9 PARTS WERE NOT CHECKED AGAINST A DATASHEET",
        ),
        (
            {"status": "failed", "unchecked_parts": ["U1"]},
            "FINDINGS REMAIN (standard check), AND 1 PART WAS NOT CHECKED AGAINST A DATASHEET",
        ),
        ({"status": "error"}, "INCOMPLETE, NOT A PASS (standard check)"),
        (
            {"needs_repairs": True},
            "PASSED ONLY WITH REPAIRS (standard check): your source design still has the faults",
        ),
    ],
)
def test_headline(change, text):
    run = Run(id="r", design_path="x", config=RunConfig(), status="passed", created=0)
    assert headline(run.model_copy(update=change)) == text
