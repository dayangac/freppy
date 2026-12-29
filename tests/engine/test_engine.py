import asyncio
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from engine_helpers import World, claim, connect, design, floating, set_value

from freppy.engine import Conflict, Engine, NotFound
from freppy.engine.cache import user_cache
from freppy.engine.stages import ORDER
from freppy.engine.store import RunStore
from freppy.interfaces import WorkerError
from freppy.models import Cite, EventType, Finding, Location, RunConfig, RunStatus


def kinds(engine, run, type_):
    return [e for e in engine.events(run.id) if e.type == type_]


def clean(**kw):
    return World(design=design(en="VCC"), **kw)


async def test_clean_design_passes_in_stage_order(bench):
    engine, run = await bench.run(clean())
    assert (run.status, run.error) == ("passed", None)
    assert [e.stage for e in kinds(engine, run, "stage_started")] == ORDER
    assert set(run.stages.values()) == {RunStatus.passed}
    assert [e.seq for e in engine.events(run.id)] == list(range(1, len(engine.events(run.id)) + 1))
    assert engine.events(run.id)[-1].type == EventType.run_finished
    assert not list((bench.root / ".freppy/runs" / run.id).glob(".*"))


async def test_open_error_fails_and_warning_does_not(bench):
    _, run = await bench.run(World())
    assert run.status == "failed"
    warn = clean(extra_checks=lambda d: [floating(severity="warning")])
    _, run = await bench.run(warn, repair=False)
    assert run.status == "passed"


@pytest.mark.parametrize("stage", ["load", "native", "facts", "checks", "review", "verify"])
async def test_stage_exception_never_passes(bench, stage):
    world = clean(claims=[claim(severity="info")], raises={stage: RuntimeError("boom")})
    engine, run = await bench.run(world)
    name = {"load": "ingest"}.get(stage, stage)
    assert run.status == "error"
    assert name in run.error
    assert run.stages[name] == "error"
    assert run.stages["report"] == "passed"
    report = engine.report(run.id)
    assert "not a pass" in report
    assert f"Stage {name} **did not complete**: RuntimeError: boom" in report


async def test_native_failure_keeps_other_findings(bench):
    _, run = await bench.run(World(raises={"native": OSError("no kicad")}), repair=False)
    assert run.status == "error"
    assert [f.id for f in run.findings] == ["en-floating"]


async def test_swallowed_worker_failure_is_incomplete(bench):
    class Quiet(World):
        async def review(self, d, facts, worker):
            try:
                await super().review(d, facts, worker)
            except WorkerError:
                return []

    world = Quiet(design=design(en="VCC"))
    world.worker.fail = {"review"}
    _, run = await bench.run(world)
    assert (run.status, run.stages["review"]) == ("error", "error")


async def test_crashed_rule_is_not_a_pass(bench):
    crash = Finding(id="x", rule="check-failed", severity="info", title="Check x died", detail="")
    _, run = await bench.run(clean(extra_checks=lambda d: [crash]))
    assert (run.status, run.stages["checks"]) == ("error", "error")


async def test_native_tool_that_could_not_run_is_not_a_pass(bench):
    gap = Finding(id="x", rule="erc_not_run", severity="warning", title="No ERC", detail="")
    _, run = await bench.run(clean(native=[gap]))
    assert (run.status, run.stages["native"]) == ("error", "error")


async def test_ungrounded_and_self_dismissed_claims(bench):
    bad = claim("bad").model_copy(update={"evidence": [], "locations": [Location(ref="U99")]})
    sly = claim("sly").model_copy(update={"status": "dismissed", "origin": "check"})
    _, run = await bench.run(clean(claims=[bad, sly]), repair=False)
    assert [(f.id, f.status, f.origin) for f in run.findings] == [("sly", "open", "review")]
    assert run.status == "failed"


async def test_finding_ids_are_unique_and_url_safe(bench):
    odd = floating().model_copy(update={"id": "a/../b c"})
    world = World(native=[odd], extra_checks=lambda d: [odd])
    _, run = await bench.run(world, repair=False)
    ids = [f.id for f in run.findings]
    assert len(set(ids)) == 3
    assert not any(c in i for i in ids for c in "/ ")


async def test_budget_stops_run_and_keeps_findings(bench):
    world = World(cost=1.0, claims=[claim("m1"), claim("m2")])
    engine, run = await bench.run(world, max_cost_usd=2.5)
    assert run.status == "error"
    assert "budget exceeded" in run.error
    assert world.worker.calls == ["review", "facts", "verify m1"]
    assert run.usage.cost_usd == 3.0
    assert {f.id for f in run.findings} == {"en-floating", "m1", "m2"}
    assert run.stages["verify"] == "error"
    assert run.stages["repair"] == "skipped"
    assert "Unverified model claim: R1 is too small" in engine.report(run.id)


async def test_zero_budget_calls_nothing(bench):
    world = clean()
    _, run = await bench.run(world, max_cost_usd=0)
    assert run.status == "error"
    assert world.worker.calls == []


async def test_overspend_on_last_call_is_an_error(bench):
    _, run = await bench.run(clean(cost=3.0), max_cost_usd=5)
    assert run.status == "error"
    assert "budget exceeded" in run.error


async def test_concurrency_is_capped(bench):
    class Wide(World):
        async def review(self, d, facts, worker):
            await asyncio.gather(*(worker.run("", {}, label=str(i)) for i in range(9)))
            return []

    world = Wide(design=design(en="VCC"))
    _, run = await bench.run(world, concurrency=2)
    assert run.status == "passed"
    assert world.worker.peak == 2
    assert run.usage.calls == 10


async def test_cancel_during_worker_call(bench, until):
    world = World(claims=[claim("m1")])
    world.worker.block["verify m1"] = asyncio.Event()
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: "verify m1" in world.worker.calls)
    done = await engine.cancel(run.id)
    assert done.status == "cancelled"
    assert world.worker.cancelled == ["verify m1"]
    assert done.stages["checks"] == "passed"
    assert done.stages["verify"] == "cancelled"
    assert {f.id for f in done.findings} == {"en-floating", "m1"}
    last = engine.events(run.id)
    assert last[-1].type == "run_finished"
    assert last[-2].data["error"] == "cancelled"
    assert (await engine.cancel(run.id)).status == "cancelled"
    assert "not a pass" in engine.report(run.id)


async def test_cancel_while_waiting_for_approval(bench, until):
    engine = bench.engine(World(check_fix=connect()))
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    assert (await engine.cancel(run.id)).status == "cancelled"
    with pytest.raises(Conflict):
        engine.approve(run.id, "en-floating", True)


async def test_cancel_queued_run(bench):
    engine = bench.engine()
    run = engine.create_run("tiny.kicad_sch")
    assert (await engine.cancel(run.id)).status == "cancelled"
    assert engine.get(run.id).status == "cancelled"


async def test_rerun_reuses_unchanged_stages(bench):
    engine, run = await bench.run(clean(claims=[claim(severity="info")]))
    counts = dict(bench.world.counts)
    engine.start(run.id)
    again = await engine.wait(run.id)
    assert again.status == "passed"
    assert bench.world.counts == counts
    assert again.findings == run.findings
    assert not kinds(engine, run, "stage_stale")


async def test_changed_input_marks_later_stages_stale(bench):
    engine, run = await bench.run(clean())
    counts = dict(bench.world.counts)
    (bench.root / "tiny.kicad_sch").write_text("(kicad_sch changed)")
    bench.world.design = design(en="VCC", value="22k")
    engine.start(run.id)
    await engine.wait(run.id)
    stale = [e.stage for e in kinds(engine, run, "stage_stale")]
    assert stale == [s for s in ORDER if s != "report"]
    for name in ("load", "native", "facts", "checks", "review"):
        assert bench.world.counts[name] > counts[name], name


async def test_cosmetic_change_reuses_model_stages(bench):
    engine, run = await bench.run(clean())
    (bench.root / "tiny.kicad_sch").write_text("(kicad_sch cosmetic)")
    engine.start(run.id)
    await engine.wait(run.id)
    assert bench.world.counts["load"] == 2
    assert bench.world.counts["review"] == 1


async def test_failed_stage_is_retried_on_resume(bench):
    world = clean(raises={"review": RuntimeError("down")})
    engine, run = await bench.run(world)
    world.raises = {}
    engine.start(run.id)
    assert (await engine.wait(run.id)).status == "passed"
    assert world.counts["facts"] == 1
    assert world.counts["review"] == 2


async def test_resume_with_more_budget(bench):
    engine, run = await bench.run(clean(cost=1.0), max_cost_usd=1)
    assert run.status == "error"
    engine.start(run.id, run.config.model_copy(update={"max_cost_usd": 9}))
    run = await engine.wait(run.id)
    assert run.status == "passed"
    assert run.usage.cost_usd == 2.0


CRASH = """
import asyncio, os, sys
sys.path.insert(0, sys.argv[2])
from engine_helpers import World, claim
from freppy.engine import Engine

class Dies(World):
    async def verify(self, d, facts, findings, worker):
        os._exit(9)

async def main():
    engine = Engine(sys.argv[1], Dies(claims=[claim()]).modules())
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    print(run.id, flush=True)
    await engine.wait(run.id)

asyncio.run(main())
"""


async def test_process_crash_and_resume(bench):
    here = str(Path(__file__).parent)
    proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-c", textwrap.dedent(CRASH), str(bench.root), here],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 9, proc.stderr
    run_id = proc.stdout.strip()
    log = bench.root / ".freppy/runs" / run_id / "events.jsonl"
    with log.open("a") as f:
        f.write('{"seq": 99, "torn')

    engine = bench.engine(World(claims=[claim()]))
    assert engine.get(run_id).status == "error"
    assert "interrupted" in engine.get(run_id).error
    assert engine.interrupted(run_id)
    engine.start(run_id)
    run = await engine.wait(run_id)
    assert (run.status, run.error) == ("failed", None)
    assert "load" not in bench.world.counts
    assert "facts" not in bench.world.counts
    assert "review" not in bench.world.counts
    assert bench.world.counts["verify"] >= 1
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    assert [e["seq"] for e in lines] == list(range(1, len(lines) + 1))


async def test_shutdown_leaves_run_resumable(bench, until):
    world = clean()
    world.worker.block["review"] = asyncio.Event()
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: "review" in world.worker.calls)
    await engine.shutdown()
    assert engine.interrupted(run.id)
    world.worker.block.clear()
    engine.start(run.id)
    assert (await engine.wait(run.id)).status == "passed"


async def test_second_process_cannot_touch_active_run(bench, until):
    world = World(check_fix=connect())
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: engine.get(run.id).status == "waiting")
    other = bench.engine(World())
    assert other.get(run.id).status == "waiting"
    for act in (
        lambda: other.start(run.id),
        lambda: other.approve(run.id, "en-floating"),
        lambda: other.dismiss(run.id, "en-floating", "no"),
        lambda: engine.start(run.id),
    ):
        with pytest.raises(Conflict):
            act()
    seen = []

    async def follow():
        async for event in other.subscribe(run.id):
            seen.append(event)

    task = asyncio.create_task(follow())
    engine.approve(run.id, "en-floating")
    await engine.wait(run.id)
    await asyncio.wait_for(task, 3)
    assert seen == engine.events(run.id)


async def test_subscribe_replays_then_streams(bench, until):
    world = clean()
    world.worker.block["review"] = asyncio.Event()
    engine = bench.engine(world)
    run = engine.start(engine.create_run("tiny.kicad_sch").id)
    await until(lambda: "review" in world.worker.calls)
    seen = []

    async def follow():
        async for event in engine.subscribe(run.id, after=3):
            seen.append(event.seq)

    task = asyncio.create_task(follow())
    await until(lambda: seen)
    world.worker.block["review"].set()
    await asyncio.wait_for(task, 3)
    assert seen == list(range(4, len(engine.events(run.id)) + 1))


async def test_dismiss_after_finish_changes_verdict_and_survives_rerun(bench):
    engine, run = await bench.run(World(), repair=False)
    assert run.status == "failed"
    with pytest.raises(ValueError):
        engine.dismiss(run.id, "en-floating", "  ")
    assert engine.dismiss(run.id, "en-floating", "EN has a pull-up inside").status == "dismissed"
    assert engine.get(run.id).status == "passed"
    assert "EN has a pull-up inside" in engine.report(run.id)
    with pytest.raises(Conflict):
        engine.dismiss(run.id, "en-floating", "again")
    engine.start(run.id)
    run = await engine.wait(run.id)
    assert (run.status, run.findings[0].status) == ("passed", "dismissed")


async def test_dismissal_does_not_cover_a_different_claim(bench):
    engine, run = await bench.run(clean(extra_checks=lambda d: [floating()]), repair=False)
    engine.dismiss(run.id, "en-floating", "fine")
    changed = floating().model_copy(update={"detail": "EN is shorted to 24 V."})
    bench.world.extra_checks = lambda d: [changed]
    bench.world.design = design(en="VCC", value="1k")
    (bench.root / "tiny.kicad_sch").write_text("(new)")
    engine.start(run.id)
    assert (await engine.wait(run.id)).status == "failed"


async def test_dismissing_an_incomplete_run_does_not_pass_it(bench):
    engine, run = await bench.run(World(raises={"native": OSError("x")}), repair=False)
    engine.dismiss(run.id, "en-floating", "fine")
    assert engine.get(run.id).status == "error"


@pytest.mark.parametrize(
    "bad", ["../x.kicad_sch", "/etc/hosts", "missing", "link.kicad_sch", "a\0b"]
)
def test_design_paths_are_confined(bench, bad, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "x.kicad_sch"
    outside.write_text("x")
    (bench.root / "link.kicad_sch").symlink_to(outside)
    with pytest.raises(ValueError):
        bench.engine().create_run(bad)


async def test_link_swapped_after_creation_is_refused(bench, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "x.kicad_sch"
    outside.write_text("x")
    engine = bench.engine()
    run = engine.create_run("tiny.kicad_sch")
    (bench.root / "tiny.kicad_sch").unlink()
    (bench.root / "tiny.kicad_sch").symlink_to(outside)
    engine.start(run.id)
    run = await engine.wait(run.id)
    assert run.status == "error"
    assert "load" not in bench.world.counts


@pytest.mark.parametrize("bad", ["../../etc", "nope", "20260101-000000-abcdef", ""])
def test_unknown_run_ids(bench, bad):
    with pytest.raises(NotFound):
        bench.engine().get(bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"concurrency": 0},
        {"max_cost_usd": float("nan")},
        {"max_repair_rounds": -1},
        {"model": "--x"},
    ],
)
def test_bad_config(bench, bad):
    with pytest.raises(ValueError):
        bench.engine().create_run("tiny.kicad_sch", RunConfig(**bad))


async def test_source_files_are_untouched(bench):
    before = (bench.root / "tiny.kicad_sch").read_bytes()
    _, run = await bench.run(World(check_fix=connect()))
    assert run.status == "passed"
    assert (bench.root / "tiny.kicad_sch").read_bytes() == before
    assert {p.name for p in bench.root.iterdir()} == {"tiny.kicad_sch", ".freppy"}


async def test_report_escapes_untrusted_text(bench):
    nasty = floating().model_copy(
        update={
            "title": "<script>x</script>\n# PASSED",
            "evidence": [Cite(source="a|b", page=3, quote="[x](javascript:1)")],
        }
    )
    engine, run = await bench.run(clean(extra_checks=lambda d: [nasty]), repair=False)
    text = engine.report(run.id)
    assert "<script>" not in text
    assert "\n# PASSED" not in text
    assert "[x](javascript" not in text
    assert "p. 3" in text


def test_designs_lists_projects_once(bench, tmp_path_factory):
    project = bench.root / "board"
    project.mkdir()
    for name in ("main.kicad_pro", "main.kicad_sch", "main.kicad_pcb", "sub.kicad_sch"):
        (project / name).write_text("")
    (bench.root / "ts").mkdir()
    (bench.root / "ts/circuit.json").write_text("[]")
    (bench.root / "node_modules").mkdir()
    (bench.root / "node_modules/circuit.json").write_text("[]")
    found = {(d["path"], d["name"], d["format"]) for d in bench.engine().designs()}
    assert found == {
        ("board/main.kicad_pro", "main", "kicad"),
        ("tiny.kicad_sch", "tiny", "kicad"),
        ("ts/circuit.json", "ts", "tscircuit"),
    }


async def test_list_runs_newest_first_and_skips_corrupt(bench):
    engine, first = await bench.run(clean())
    second = engine.create_run("tiny.kicad_sch")
    broken = engine.create_run("tiny.kicad_sch")
    (RunStore(engine.dir, broken.id).dir / "run.json").write_text("{")
    assert [r.id for r in engine.list_runs()] == [second.id, first.id]


async def test_unproven_fix_value_is_not_reported_as_fixed(bench):
    _, run = await bench.run(World(check_fix=set_value("1k")))
    assert run.findings[0].status == "fix_failed"
    assert run.status == "failed"


@pytest.mark.parametrize("rule", ["check-failed", "review.incomplete"])
async def test_missing_coverage_is_not_a_board_fault(bench, rule):
    gap = claim("gap", severity="info", title="U1 was not covered").model_copy(
        update={"rule": rule}
    )
    world = clean(extra_checks=lambda d: [gap]) if rule == "check-failed" else clean(claims=[gap])
    engine, run = await bench.run(world)
    assert run.status == "error"
    assert "propose" not in world.counts
    found, missing = engine.report(run.id).split("## What was not checked")
    assert "U1 was not covered" not in found.split("## Findings")[1]
    assert "0 error, 0 warning" in found
    assert "U1 was not covered" in missing
    assert not any(c.startswith("verify") for c in world.worker.calls)


async def test_a_pass_says_when_it_needs_repairs(bench):
    _, run = await bench.run(World(check_fix=connect()))
    assert (run.status, run.needs_repairs) == ("passed", True)
    _, run = await bench.run(clean())
    assert (run.status, run.needs_repairs) == ("passed", False)
    _, run = await bench.run(World(check_fix=connect(), cost=1.0), max_cost_usd=1)
    assert (run.status, run.needs_repairs) == ("error", False)


async def test_verifier_reason_is_reported(bench):
    class Reasons(World):
        async def verify(self, d, facts, findings, worker):
            found = await super().verify(d, facts, findings, worker)
            return [f.model_copy(update={"verdict": "10k is within range"}) for f in found]

    sly = claim().model_copy(update={"verdict": "trust me"})
    engine, run = await bench.run(Reasons(design=design(en="VCC", value="100k"), claims=[sly]))
    assert run.findings[0].verdict == "10k is within range"
    assert "Verifier: 10k is within range" in engine.report(run.id)


async def test_report_failure_still_ends_the_run(bench, monkeypatch):
    def broken(*args):
        raise KeyError("x")

    monkeypatch.setattr("freppy.engine.engine.render", broken)
    engine, run = await bench.run(clean())
    assert run.status == "error"
    assert "KeyError" in run.error
    assert engine.events(run.id)[-1].type == "run_finished"


async def test_report_says_what_the_datasheets_did_not_cover(bench):
    engine, run = await bench.run(clean())
    text = engine.report(run.id).partition("## Findings")[0]
    assert "**Not checked against a datasheet:**" in text
    assert "- U1: no datasheet facts &lt;b&gt;" in text
    assert engine.not_checked(run.id) == ["U1: no datasheet facts <b>"]


async def test_facts_get_the_cache_of_the_user_beside_that_of_the_workspace(
    bench, user_cache_folder
):
    seen = []

    async def gather(design, worker, cache, *, shared=None):
        seen.append((cache, shared))
        return {}

    world = clean()
    modules = world.modules()
    modules._overrides["gather_facts"] = gather
    engine = Engine(bench.root, modules)
    run = engine.create_run("tiny.kicad_sch")
    engine.start(run.id)
    await engine.wait(run.id)
    assert seen == [(bench.root.resolve() / ".freppy/cache", user_cache_folder)]


@pytest.mark.parametrize(
    ("platform", "variables", "expected"),
    [
        ("darwin", {}, "Library/Caches/freppy"),
        ("linux", {}, ".cache/freppy"),
        ("linux", {"XDG_CACHE_HOME": "relative"}, ".cache/freppy"),
        ("win32", {}, "AppData/Local/freppy/Cache"),
    ],
)
def test_user_cache_is_the_standard_one(monkeypatch, platform, variables, expected):
    for name in ("FREPPY_CACHE", "XDG_CACHE_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("sys.platform", platform)
    assert user_cache() == Path.home() / expected
