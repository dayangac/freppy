import pytest
from engine_helpers import World, claim, connect, design, floating, set_value

from freppy.engine import Conflict
from freppy.interfaces import WorkerError
from freppy.models import EditOp, Finding, Fix, Location


def note(id_, severity):
    return Finding(
        id=id_,
        rule=id_,
        severity=severity,
        title=f"{id_} appeared",
        detail="",
        locations=[Location(ref="R1")],
    )


async def test_check_fix_is_applied_and_rechecked(bench):
    engine, run = await bench.run(World(check_fix=connect()))
    assert run.status == "passed"
    assert run.findings[0].status == "fixed"
    assert engine.design(run.id, "original").part("U1").pin("3").net is None
    assert engine.design(run.id, "repaired").part("U1").pin("3").net == "VCC"
    report = engine.report(run.id)
    assert "your source design still has the faults" in report
    assert "- [ ] Connect U1 pin 3 to net VCC" in report
    assert "Rechecked on the repaired copy: `en-floating`" in report
    assert "ERC was not rerun on the repaired design" in report


async def test_model_finding_is_reverified(bench):
    world = World(design=design(en="VCC"), claims=[claim()], proposals=[set_value("100k")])
    _, run = await bench.run(world)
    assert (run.status, run.findings[0].status) == ("passed", "fixed")
    assert world.worker.calls.count("verify m1") == 2


async def test_failed_reverification_rolls_back(bench):
    world = World(design=design(en="VCC"), claims=[claim()], proposals=[set_value("22k")])
    engine, run = await bench.run(world, max_repair_rounds=1)
    assert (run.status, run.findings[0].status) == ("failed", "fix_failed")
    with pytest.raises(LookupError):
        engine.design(run.id, "repaired")


async def test_verifier_failure_does_not_count_as_fixed(bench):
    class Flaky(World):
        async def verify(self, d, facts, findings, worker):
            if d.part("R1").value == "100k":
                raise WorkerError("timeout")
            return [f.model_copy(update={"proof": "datasheet"}) for f in findings]

    world = Flaky(design=design(en="VCC"), claims=[claim()], proposals=[set_value("100k")])
    _, run = await bench.run(world, max_repair_rounds=1)
    assert run.findings[0].status == "fix_failed"


async def test_new_equal_finding_rolls_back(bench):
    world = World(
        check_fix=connect(),
        extra_checks=lambda d: [note("short", "error")] if d.part("U1").pin("3").net else [],
    )
    engine, run = await bench.run(world, max_repair_rounds=1)
    assert run.status == "failed"
    assert [(f.id, f.status) for f in run.findings] == [("en-floating", "fix_failed")]
    assert "the repair causes: short appeared" in engine.report(run.id)


async def test_new_lower_finding_is_accepted_and_listed(bench):
    world = World(
        check_fix=connect(),
        extra_checks=lambda d: [note("minor", "warning")] if d.part("U1").pin("3").net else [],
    )
    _, run = await bench.run(world)
    assert {f.id: f.status for f in run.findings} == {"en-floating": "fixed", "minor": "open"}


async def test_raised_severity_counts_as_new(bench):
    def extra(d):
        return [note("n", "error" if d.part("U1").pin("3").net else "info")]

    _, run = await bench.run(World(check_fix=connect(), extra_checks=extra), max_repair_rounds=1)
    assert run.findings[0].status == "fix_failed"


async def test_second_round_uses_new_proposal(bench):
    world = World(check_fix=set_value("1k"), proposals=[connect()])
    _, run = await bench.run(world, max_repair_rounds=2)
    assert run.status == "passed"


async def test_rounds_are_bounded(bench):
    world = World(proposals=[set_value(str(i)) for i in range(9)])
    _, run = await bench.run(world, max_repair_rounds=3)
    assert run.status == "failed"
    assert world.counts["propose"] == 3


async def test_repeated_proposal_is_not_retried(bench):
    world = World(proposals=[set_value("1k"), set_value("1k"), set_value("1k")])
    await bench.run(world, max_repair_rounds=5)
    assert world.counts["propose"] == 2


async def test_removing_the_subject_is_refused(bench):
    edits = [EditOp(op="remove_part", ref="U1"), *set_value("1k").edits]
    edits += [EditOp(op="connect", ref="R1", pin="2", net="VCC")]
    world = World(proposals=[Fix(summary="Remove it", edits=edits)])
    world.design.parts[1].pins[1].net = None
    _, run = await bench.run(world, max_repair_rounds=1)
    assert run.findings[0].status == "fix_failed"


async def test_bad_edit_rolls_back(bench):
    fix = Fix(summary="x", edits=[EditOp(op="connect", ref="U99", pin="1", net="VCC")])
    _, run = await bench.run(World(proposals=[fix]), max_repair_rounds=1)
    assert (run.status, run.findings[0].status) == ("failed", "fix_failed")
    assert run.stages["repair"] == "passed"


async def test_errors_are_repaired_before_warnings(bench):
    world = World(claims=[claim("w", severity="warning")])
    await bench.run(world, max_repair_rounds=1)
    fixes = [c for c in world.worker.calls if c.startswith("fix")]
    assert fixes == ["fix en-floating", "fix w"]


async def test_native_findings_are_not_repaired(bench):
    native = floating(connect()).model_copy(update={"id": "erc-1", "rule": "erc"})
    engine, run = await bench.run(World(design=design(en="VCC"), native=[native]))
    assert (run.status, run.findings[0].status) == ("failed", "open")
    assert "ERC runs after all repairs" in engine.report(run.id)


async def test_approval_is_required_then_applied(bench, until):
    engine = bench.engine(World(check_fix=connect()))
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    assert engine.get(run.id).stages["repair"] == "waiting"
    asked = [e for e in engine.events(run.id) if e.type == "approval_requested"]
    assert asked[0].data["finding_id"] == "en-floating"
    with pytest.raises(LookupError):
        engine.approve(run.id, "nope", True)
    assert engine.approve(run.id, "en-floating", True).status == "running"
    with pytest.raises(Conflict):
        engine.approve(run.id, "en-floating", True)
    assert (await engine.wait(run.id)).status == "passed"


async def test_rejection_leaves_finding_open(bench, until):
    engine = bench.engine(World(check_fix=connect()))
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    engine.approve(run.id, "en-floating", False)
    run = await engine.wait(run.id)
    assert (run.status, run.findings[0].status) == ("failed", "open")
    assert "Unverified proposal" in engine.report(run.id)


async def test_dismiss_while_waiting(bench, until):
    engine = bench.engine(World(check_fix=connect()))
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    engine.dismiss(run.id, "en-floating", "internal pull-up")
    run = await engine.wait(run.id)
    assert (run.status, run.findings[0].status) == ("passed", "dismissed")


async def test_approval_survives_interruption(bench, until):
    world = World(check_fix=connect(), claims=[claim(fix=set_value("100k"))])
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    engine.approve(run.id, "en-floating", True)
    await until(lambda: engine.get(run.id).status == "waiting")
    await engine.shutdown()
    engine.start(run.id)
    await until(lambda: engine.get(run.id).status == "waiting")
    engine.approve(run.id, "m1", True)
    assert (await engine.wait(run.id)).status == "passed"
    asked = [e.data["finding_id"] for e in engine.events(run.id) if e.type == "approval_requested"]
    assert asked == ["en-floating", "m1", "m1"]


async def test_later_repair_that_undoes_a_model_fix_is_caught(bench):
    world = World(
        design=design(en="VCC"),
        claims=[claim("m1", fix=set_value("100k")), claim("m2", title="R1 is too big")],
        proposals=[set_value("1k")],
        confirm=lambda d, f: d.part("R1").value != {"m1": "100k", "m2": "1k"}[f.id],
    )
    _, run = await bench.run(world, max_repair_rounds=2)
    assert {f.id: f.status for f in run.findings} == {"m1": "fix_failed", "m2": "fixed"}
    assert run.status == "failed"


async def test_budget_ends_repair_without_losing_accepted_fix(bench):
    world = World(cost=1.0, check_fix=connect(), claims=[claim("w", severity="warning")])
    engine, run = await bench.run(world, max_cost_usd=2)
    assert run.status == "error"
    assert "budget" in run.error
    assert {f.id: f.status for f in run.findings}["en-floating"] == "fixed"
    assert engine.design(run.id, "repaired").part("U1").pin("3").net == "VCC"
    assert "treat these repairs as unproven" in engine.report(run.id)


async def test_dismissed_claim_stays_visible_but_does_not_block(bench):
    world = World(design=design(en="VCC"), claims=[claim()])
    engine, run = await bench.run(world, repair=False)
    engine.dismiss(run.id, "m1", "R1 is right")
    run = engine.get(run.id)
    assert (run.status, run.findings[0].status) == ("passed", "dismissed")
    report = engine.report(run.id)
    assert "R1 is too small" in report
    assert "Dismissed by the user: R1 is right" in report


async def test_repair_is_accepted_when_the_verifier_refutes_the_claim(bench):
    world = World(design=design(en="VCC"), claims=[claim()], proposals=[set_value("100k")])
    _, run = await bench.run(world)
    assert (run.status, run.findings[0].status) == ("passed", "fixed")


@pytest.mark.parametrize(("severity", "status"), [("error", "failed"), ("warning", "error")])
async def test_claim_that_was_not_judged_is_unverified(bench, severity, status):
    world = World(
        design=design(en="VCC"),
        claims=[claim(severity=severity)],
        raises={"verify": RuntimeError("x")},
    )
    engine, run = await bench.run(world, repair=False)
    assert (run.status, run.stages["verify"]) == (status, "error")
    assert run.findings[0].status == "open"
    assert "Not verified" in engine.report(run.id)


async def test_silent_verifier_does_not_accept_a_repair(bench):
    world = World(
        design=design(en="VCC"),
        claims=[claim()],
        proposals=[set_value("100k")],
        silent=lambda d: ("m1",) if d.part("R1").value == "100k" else (),
    )
    _, run = await bench.run(world, max_repair_rounds=1)
    assert (run.status, run.findings[0].status) == ("failed", "fix_failed")


async def test_cancel_keeps_accepted_repairs_in_the_report(bench, until):
    world = World(check_fix=connect(), claims=[claim(fix=set_value("100k"))])
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    engine.approve(run.id, "en-floating", True)
    await until(lambda: engine.get(run.id).status == "waiting")
    await engine.cancel(run.id)
    report = engine.report(run.id)
    assert "- [ ] Connect U1 pin 3 to net VCC" in report
    assert "treat these repairs as unproven" in report
    assert engine.design(run.id, "repaired").part("U1").pin("3").net == "VCC"
    engine.start(run.id, run.config.model_copy(update={"repair": False}))
    await engine.wait(run.id)
    assert "## Repairs" not in engine.report(run.id)
