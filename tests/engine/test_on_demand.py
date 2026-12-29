import pytest
from engine_helpers import World, claim, connect, design, floating

from freppy.engine.findings import tally
from freppy.engine.report import headline
from freppy.engine.stages import open_questions
from freppy.models import Cite, Finding, Location, Run, RunConfig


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


async def test_a_claim_that_a_check_confirms_says_so(bench):
    world = World(claims=[about_en(), claim("m2")])
    engine, run = await bench.run(world, repair=False)
    by_id = {f.id: f for f in run.findings}
    for one in ("m1", "en-floating"):
        assert by_id[one].status == "open"
        assert by_id[one].verdict.startswith("Both agree")
    assert run.faults[0] == ["en-floating", "m1"]
    text = engine.report(run.id)
    assert "- Both agree: a code check and the model review" in text
    assert "1 claim confirmed by code checks, 1 of 1 claim quotes a datasheet" in text


@pytest.mark.parametrize(
    "other",
    [
        about_en(pin="1"),
        about_en().model_copy(update={"rule": "review.other"}),
        about_en().model_copy(update={"locations": [Location(ref="U1")]}),
    ],
    ids=["other pin", "other fault", "no pin"],
)
async def test_a_claim_that_no_check_confirms_rests_on_its_quote(bench, other):
    _, run = await bench.run(World(claims=[other]), repair=False)
    assert next(f for f in run.findings if f.id == "m1").proof == "datasheet"


async def test_a_milder_check_does_not_confirm_a_severe_claim(bench):
    world = World(design=design(en="VCC"), claims=[about_en()])
    world.extra_checks = lambda d: [floating(severity="warning")]
    _, run = await bench.run(world, repair=False)
    assert next(f for f in run.findings if f.id == "m1").proof == "datasheet"


async def test_agreement_is_free_so_it_survives_an_empty_budget(bench):
    world = World(claims=[about_en()])
    world.worker.prices = {"review": 9}
    _, run = await bench.run(world, repair=False, max_cost_usd=5)
    assert run.stages["verify"] == "passed"
    assert (run.status, run.error) == ("failed", None)


async def test_each_stage_shows_its_cost_and_its_findings(bench):
    world = World(claims=[about_en(), claim("m2")])
    world.worker.prices = {"review": 0.5, "facts": 0.25}
    engine, run = await bench.run(world, repair=False)
    cost = {stage: r.usage.cost_usd for stage, r in run.results.items() if r.usage.calls}
    assert cost == {"review": 0.5, "facts": 0.25}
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


class Contradicts(World):
    """Reading the datasheet of U1 shows that its footprint is of another package."""

    wrong = Finding(
        id="review-package-1", rule="review.footprint", severity="error",
        title="U1 is a VQFN part on the footprint SOT-23", detail="It will not fit.",
        locations=[Location(ref="U1")], origin="review",
        evidence=[Cite(source="reg.pdf", page=9, quote="REGRHB VQFN")],
    )  # fmt: skip

    def modules(self):
        made = super().modules()
        made._overrides["facts_findings"] = lambda d, cache: [self.wrong]
        return made


async def test_a_contradiction_found_in_a_datasheet_is_listed(bench):
    world = Contradicts(design=design(en="VCC"))
    engine, run = await bench.run(world, repair=False)
    found = next(f for f in run.findings if f.id == "review-package-1")
    assert (found.status, found.origin) == ("open", "review")
    assert found.proof == "datasheet"
    assert "review-package-1" in run.results["facts"].added
    assert run.status == "failed"
    before = list(world.worker.calls)
    engine.start(run.id)
    again = await engine.wait(run.id)
    assert (again.status, again.findings) == (run.status, run.findings)
    assert world.worker.calls == before


async def test_an_unjudged_contradiction_is_not_shown_as_confirmed(bench):
    world = Contradicts(design=design(en="VCC"), raises={"verify": RuntimeError("x")})
    _, run = await bench.run(world, repair=False)
    assert run.findings[0].verdict.startswith("Not verified")


async def test_a_contradiction_that_the_review_reported_too_is_listed_once(bench):
    same = Contradicts.wrong.model_copy(update={"id": "m1", "title": "U1 does not fit"})
    world = Contradicts(design=design(en="VCC"), claims=[same], confirm=lambda d, f: True)
    _, run = await bench.run(world, repair=False)
    assert [f.id for f in run.findings if f.rule == "review.footprint"] == ["m1"]


@pytest.mark.parametrize("claims", [[unsourced(claim("m1"))], []])
async def test_a_deep_check_reads_the_parts_of_open_questions_first(bench, claims):
    reads = []

    class Reads(World):
        async def gather_facts(self, d, worker, cache, *, claims=None, budget_usd=None):
            reads.append((claims and [f.id for f in claims], budget_usd))
            return await super().gather_facts(d, worker, cache)

    world = Reads(design=design(en="VCC"), claims=claims, confirm=lambda d, f: False)
    world.worker.prices = {"facts": 1}
    await bench.run(world, repair=False, deep=True, max_cost_usd=5)
    assert reads == ([(["m1"], 4), (None, 3)] if claims else [(None, 4)])
