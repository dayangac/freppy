import asyncio

import pytest
from engine_helpers import World, claim, connect, design, one_page_pdf

from freppy.engine import Engine
from freppy.interfaces import WorkerError
from freppy.models import EventType, Part, PartFacts, RunConfig


class Greedy(World):
    """Asks for the facts of many parts, whatever they cost, as a large board does."""

    parts = 160

    def __init__(self, prices=None, **kw):
        super().__init__(**kw)
        self.worker.prices = {"review": 0.5, "facts": 0.4, "verify": 0.1, **(prices or {})}

    async def gather_facts(self, d, worker, cache, *, claims=None, budget_usd=None):
        self._count("facts")
        self.got = claims, budget_usd

        async def one(i):
            try:
                await worker.run("", {}, label=f"facts {i}")
            except WorkerError:
                return None
            return PartFacts(mpn=str(i), source="x.pdf")

        found = await asyncio.gather(*(one(i) for i in range(self.parts)))
        return {f"P{i}": f for i, f in enumerate(found) if f}

    def facts_notes(self, d, facts, cache):
        short = [p.ref for p in d.parts if p.ref[0] == "P" and p.ref not in facts]
        why = "no datasheet facts (not read, because the budget of this step was used up)"
        return [f"{ref}: {why}. Raise the budget to read it." for ref in short]

    def modules(self):
        made = super().modules()
        made._overrides["facts_notes"] = self.facts_notes
        return made


def greedy(**kw):
    board = design(en="VCC")
    board.parts += [Part(ref=f"P{i}", value="IC") for i in range(Greedy.parts)]
    return Greedy(design=board, **kw)


def spent(world, label):
    return sum(c.startswith(label) for c in world.worker.calls)


async def test_facts_that_overspend_leave_review_and_verification_their_share(bench):
    world = greedy(claims=[claim("m1"), claim("m2")], confirm=lambda d, f: f.id == "m1")
    engine, run = await bench.run(world, max_cost_usd=5, repair=False)
    assert world.worker.calls[0] == "review"
    assert 0 < spent(world, "facts") < Greedy.parts
    assert run.usage.cost_usd <= 5
    assert spent(world, "verify") == 2
    assert {f.id: f.status for f in run.findings} == {"m1": "open", "m2": "dismissed"}
    assert run.stages["facts"] == run.stages["verify"] == "passed"
    assert run.status == "failed"
    left = Greedy.parts - spent(world, "facts")
    assert len(run.unchecked_parts) == len(run.not_checked) == left
    assert run.not_checked == engine.not_checked(run.id)


async def test_a_pass_with_facts_cut_short_says_so_in_the_headline(bench):
    world = greedy()
    engine, run = await bench.run(world, max_cost_usd=5)
    left = Greedy.parts - spent(world, "facts")
    assert (run.status, run.error) == ("passed", None)
    text = f"BUT {left} PARTS WERE NOT CHECKED AGAINST A DATASHEET"
    assert f"**Result: PASSED (standard check), {text}**" in engine.report(run.id)
    assert "stopped by the budget" in engine.report(run.id)
    whole = greedy()
    engine, run = await bench.run(whole, max_cost_usd=500)
    assert run.unchecked_parts == []
    assert "**Result: PASSED (standard check): no faults found**" in engine.report(run.id)
    assert "--deep" not in engine.report(run.id)


async def test_order_and_what_the_facts_stage_is_told(bench):
    world = Greedy(claims=[claim("m1")])
    engine, run = await bench.run(world, max_cost_usd=5, repair=False)
    started = [e.stage for e in engine.events(run.id) if e.type == EventType.stage_started]
    assert started[:6] == ["ingest", "native", "review", "facts", "checks", "verify"]
    assert list(run.stages) == [*started[:6], "repair", "recheck", "report"]
    claims, budget = world.got
    assert claims == []
    assert budget == pytest.approx(3.5)
    await bench.run(world, max_cost_usd=5, repair=False, deep=True)
    assert world.got[0] is None


async def test_claims_survive_when_nothing_is_left_to_verify_them(bench):
    world = greedy(prices={"review": 9}, claims=[claim("m1", fix=connect())])
    engine, run = await bench.run(world, max_cost_usd=5)
    assert world.worker.calls == ["review"]
    (kept,) = run.findings
    assert (kept.id, kept.status) == ("m1", "open")
    assert kept.verdict.startswith("Not verified")
    assert run.status == "failed"
    assert run.error.startswith("1 unverified claim to check yourself; ")
    assert "budget exceeded" in run.error
    for stage in ("verify", "repair"):
        assert run.stages[stage] == "skipped"
        assert stage in run.error
    assert run.stages["facts"] == run.stages["checks"] == "passed"
    assert "Unverified model claim: R1 is too small" in engine.report(run.id)


@pytest.mark.parametrize("silent", ["no answer", "unverified"])
async def test_an_unverified_error_must_be_settled_by_a_person(bench, silent):
    world = greedy(claims=[claim("m1")])
    if silent == "no answer":
        world.silent = lambda d: ("m1",)
    else:
        world.claims[0].detail = "unverified"
    engine, run = await bench.run(world, max_cost_usd=500)
    assert run.status == "failed"
    assert run.error.startswith("1 unverified claim to check yourself")
    assert run.findings[0].verdict.startswith("Not verified")
    assert "1 unverified claim to check yourself" in engine.report(run.id)
    engine.dismiss(run.id, "m1", "R1 is right")
    run = engine.get(run.id)
    assert (run.status, run.error) == ("passed", None)


async def test_an_unverified_claim_does_not_hide_a_check_that_never_ran(bench):
    world = greedy(claims=[claim("m1")], silent=lambda d: ("m1",), raises={"checks": OSError("x")})
    _, run = await bench.run(world, max_cost_usd=500)
    assert run.status == "error"
    assert "checks" in run.error
    assert "1 unverified claim to check yourself" in run.error


async def test_facts_already_paid_for_are_used_when_the_budget_is_gone(bench):
    class Cached(Greedy):
        async def gather_facts(self, d, worker, cache, *, claims=None, budget_usd=None):
            self._count("facts")
            return {"U1": PartFacts(mpn="REG", source="reg.pdf")}

    world = Cached(prices={"review": 9}, design=design(en="VCC"))
    engine, run = await bench.run(world, max_cost_usd=5)
    assert list(engine.facts(run.id)) == ["U1"]


async def test_unverified_claim_is_never_repaired(bench):
    world = greedy(claims=[claim("m1")], silent=lambda d: ("m1",), proposals=[connect()])
    _, run = await bench.run(world, max_cost_usd=50, repair=True)
    assert run.findings[0].verdict.startswith("Not verified")
    assert not world.asked


async def test_claims_are_reported_when_the_verifier_crashes_or_the_run_is_cancelled(bench, until):
    _, run = await bench.run(greedy(claims=[claim("m1")], raises={"verify": RuntimeError("x")}))
    assert [f.id for f in run.findings] == ["m1"]
    world = World(claims=[claim("m1")])
    world.worker.block["facts"] = asyncio.Event()
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: "facts" in world.worker.calls)
    done = await engine.cancel(run.id)
    assert {f.id for f in done.findings} == {"m1", "en-floating"}


async def test_facts_still_run_after_a_failed_review(bench):
    world = greedy(raises={"review": RuntimeError("down")})
    _, run = await bench.run(world, max_cost_usd=2)
    assert run.stages["review"] == "error"
    assert run.stages["facts"] == run.stages["checks"] == "passed"
    assert run.status == "error"


async def test_check_finding_that_facts_disprove_is_withdrawn(bench):
    class Informed(World):
        def run_checks(self, d, facts):
            return [] if facts else super().run_checks(d, facts)

    _, run = await bench.run(Informed())
    (gone,) = run.findings
    assert gone.status == "dismissed"
    assert gone.verdict.startswith("Withdrawn")
    assert run.status == "passed"


async def test_more_budget_continues_the_facts_and_the_same_budget_reuses_them(bench):
    world = greedy()
    engine, run = await bench.run(world, max_cost_usd=5)
    first = spent(world, "facts")
    engine.start(run.id)
    await engine.wait(run.id)
    assert spent(world, "facts") == first
    engine.start(run.id, run.config.model_copy(update={"max_cost_usd": 500}))
    run = await engine.wait(run.id)
    assert spent(world, "facts") == first + Greedy.parts
    assert not any("budget" in n for n in run.not_checked)


async def test_review_cannot_take_the_share_of_verification(bench):
    class Chatty(Greedy):
        async def review(self, d, facts, worker):
            for i in range(50):
                try:
                    await worker.run("", {}, label=f"review {i}")
                except WorkerError:
                    break
            return self.claims

    world = Chatty(design=design(en="VCC"), claims=[claim("m1")])
    _, run = await bench.run(world, max_cost_usd=5)
    assert spent(world, "review") == 4
    assert run.stages["review"] == "error"
    assert spent(world, "verify") == 1


async def test_review_is_given_the_native_findings_and_the_caches(bench, user_cache_folder):
    class Whole(World):
        async def review(self, d, facts, worker, *, native=None, cache=None, shared=None):
            self.got = native, cache, shared
            return []

    world = Whole(native=[claim("n1", severity="warning")])
    await bench.run(world)
    native, cache, shared = world.got
    assert [f.id for f in native] == ["n1"]
    assert cache.is_dir()
    assert shared == user_cache_folder


async def test_the_real_reviewer_names_the_parts_it_could_not_pay_for(bench):
    d = design(en="VCC")
    d.source = str(bench.root / "tiny.kicad_sch")
    d.parts[0].datasheet = "reg.pdf"
    (bench.root / "reg.pdf").write_bytes(one_page_pdf("REG 1 VCC 2 GND 3 EN"))
    world = greedy(claims=[claim("m1", title="U1 is wrong")], silent=lambda d: ())
    world.design = d
    world.claims[0].locations[0].ref = "U1"
    modules = world.modules()
    for name in ("gather_facts", "facts_notes"):
        modules._overrides.pop(name)
    engine = Engine(bench.root, modules)
    run = engine.start(
        engine.create_run("tiny.kicad_sch", RunConfig(max_cost_usd=0.05, deep=True)).id
    )
    run = await engine.wait(run.id)
    assert run.unchecked_parts == ["U1"]
    assert "not read, because the budget" in run.not_checked[0]
