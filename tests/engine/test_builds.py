import asyncio
import gzip
import threading

import pytest
from build_helpers import Author, candidate

from freppy.engine import Conflict, Engine, NotFound
from freppy.engine.designs import DesignShelf
from freppy.models import BuildConfig


async def make(root, author, **config):
    builds = Engine(root, author.modules()).builds
    build = builds.start(builds.create("a blinky", BuildConfig(**config)).id)
    return builds, await builds.wait(build.id)


async def test_best_board_passes_after_kicad_drc(tmp_path):
    author = Author(candidate("c1"), candidate("c2", lost_because="longer"))
    builds, build = await make(tmp_path, author, candidates=2, seed=7)
    assert (build.status, build.best, build.kicad_checked) == ("passed", "c1", True)
    assert author.calls == [("a blinky", "m", 2, 7)]
    assert [(c.id, c.design, c.lost_because) for c in build.candidates] == [
        ("c1", None, ""),
        ("c2", None, "longer"),
    ]
    assert builds.design(build.id, "c2").part("U1")
    assert builds.board(build.id).read_text() == "(kicad_pcb)"
    types = [e.type for e in builds.events(build.id)]
    assert types == ["run_started", "author", "author", "author", "log", "run_finished"]
    assert builds.listing()[0].candidates == []


async def test_kicad_rejection_moves_on_to_the_next_board(tmp_path):
    author = Author(candidate("c1"), candidate("c2", lost_because="longer"))
    author.rejects = {"c1"}
    _, build = await make(tmp_path, author)
    assert (build.status, build.best, build.kicad_checked) == ("passed", "c2", True)
    assert build.kicad == "accepted"
    assert [(c.id, c.lost_because) for c in build.candidates] == [
        ("c2", ""),
        ("c1", "KiCad DRC rejects it: Too close"),
    ]
    assert build.candidates[1].findings[0].origin == "native"


async def test_reasons_name_the_board_that_won(tmp_path):
    far = {"wire_mm": 120.0, "vias": 2}
    near = {"wire_mm": 80.0, "vias": 2}
    author = Author(
        candidate("c1", score=60.0, metrics=near),
        candidate("c2", score=55.0, metrics=near, lost_because="against c1"),
        candidate("c3", score=50.0, metrics=far, lost_because="against c1"),
        candidate("c4", score=50.0, metrics=near, lost_because="against c1"),
        candidate("c5", legal=False, lost_because="unrouted"),
    )
    author.rejects = {"c1"}
    _, build = await make(tmp_path, author)
    assert {c.id: c.lost_because for c in build.candidates} == {
        "c2": "",
        "c1": "KiCad DRC rejects it: Too close",
        "c3": "Scores 50.0 against 55.0 for c2. Longer tracks: 120.0 mm against 80.0 mm",
        "c4": "Scores 50.0 against 55.0 for c2",
        "c5": "unrouted",
    }


async def test_a_stopped_build_is_still_ranked_and_checked(tmp_path):
    author = Author(candidate("c1"), candidate("c2"))
    author.hang = asyncio.Event()
    builds = Engine(tmp_path, author.modules()).builds
    build = builds.start(builds.create("a blinky").id)
    await author.hang.wait()
    assert builds.stop(build.id).status == "running"
    builds.stop(build.id)
    build = await builds.wait(build.id)
    assert (build.status, build.best, build.kicad) == ("passed", "c1", "accepted")
    logs = [e.data["message"] for e in builds.events(build.id) if e.type == "log"]
    assert sum("Stopping" in m for m in logs) == 1
    with pytest.raises(Conflict):
        builds.stop(build.id)


async def test_a_stopped_build_without_a_legal_board_says_so(tmp_path):
    author = Author(candidate("c1", legal=False))
    author.hang = asyncio.Event()
    builds = Engine(tmp_path, author.modules()).builds
    build = builds.start(builds.create("a blinky").id)
    await author.hang.wait()
    builds.stop(build.id)
    build = await builds.wait(build.id)
    assert build.status == "failed"
    assert "stopped" in build.reasons[-1]


async def test_no_board_that_kicad_accepts_is_a_failure(tmp_path):
    author = Author(candidate("c1"), candidate("c2"))
    author.rejects = {"c1", "c2"}
    _, build = await make(tmp_path, author)
    assert (build.status, build.best, build.kicad_checked) == ("failed", "c1", False)
    assert build.kicad == "rejected"
    assert len(build.reasons) == 2


@pytest.mark.parametrize("missing", ["install", "run"])
async def test_no_pass_without_a_drc(tmp_path, missing):
    author = Author(candidate("c1"))
    author.kicad, author.gap = missing != "install", missing == "run"
    builds, build = await make(tmp_path, author)
    assert (build.status, build.best, build.kicad_checked) == ("failed", "c1", False)
    assert build.kicad == "not_run"
    assert build.reasons
    assert builds.board(build.id).exists()


async def test_unrouted_board_never_passes(tmp_path):
    node = {"ref": "U1", "pin": "1"}
    author = Author(candidate("c1", unrouted=[("VCC", node, node)]))
    _, build = await make(tmp_path, author)
    assert build.kicad == "not_run"
    assert (build.status, build.reasons) == ("failed", [
        "c1: KiCad DRC rejects it: 1 connections are not routed"])  # fmt: skip


@pytest.mark.parametrize(
    ("rule", "status"),
    [("author.budget", "error"), ("author.crash", "error"), ("author.impossible", "failed")],
)
async def test_early_end_is_told_from_an_answer(tmp_path, rule, status):
    author = Author(candidate("none", legal=False, design=False, rule=rule))
    builds, build = await make(tmp_path, author)
    assert (build.status, build.best, build.reasons) == (status, None, [rule])
    for wrong in ("none", "../../run", "x" * 200):
        with pytest.raises(NotFound):
            builds.design(build.id, wrong)
    with pytest.raises(NotFound):
        builds.board(build.id)


async def test_resume_does_not_pay_twice(tmp_path):
    author = Author(candidate("c1"), cost=0.5)
    author.prompts = ["spec", "spec", "netlist"]
    author.hang = asyncio.Event()
    builds = Engine(tmp_path, author.modules()).builds
    build = builds.start(builds.create("a blinky").id)
    await author.hang.wait()
    live = builds.get(build.id)
    assert [c.id for c in live.candidates] == ["c1"]
    cancelled = await builds.cancel(build.id)
    assert (cancelled.status, cancelled.usage.cost_usd) == ("cancelled", 1.5)
    author.hang = None
    builds.start(build.id)
    done = await builds.wait(build.id)
    assert (done.status, done.usage.cost_usd, done.usage.calls) == ("passed", 1.5, 3)
    assert len(author.worker.calls) == 3
    assert len(done.candidates) == 1


async def test_budget_is_enforced(tmp_path):
    _, build = await make(tmp_path, Author(candidate("c1"), cost=1.0), max_cost_usd=0.5)
    assert build.status == "error"
    assert build.usage.calls == 1


@pytest.mark.parametrize("kind", ["run", "build"])
async def test_cancel_before_the_first_step(tmp_path, bench, kind):
    if kind == "build":
        jobs = Engine(tmp_path, Author(candidate("c1")).modules()).builds
        job = jobs.start(jobs.create("x").id)
    else:
        from engine_helpers import World

        jobs = bench.engine(World())
        job = jobs.start(jobs.create_run("tiny.kicad_sch").id)
    assert (await jobs.cancel(job.id)).status == "cancelled"
    assert job.id not in jobs._active
    jobs.start(job.id)
    await jobs.shutdown()


@pytest.mark.parametrize(
    ("spec", "config"), [(" ", {}), ("x" * 8001, {}), ("x", {"model": "--evil"})]
)
def test_bad_requests_are_refused(tmp_path, spec, config):
    builds = Engine(tmp_path, Author().modules()).builds
    with pytest.raises(ValueError):
        builds.create(spec, BuildConfig(**config))


async def test_designs_are_stored_compressed_and_apart(tmp_path):
    builds, build = await make(tmp_path, Author(candidate("c1")))
    folder = builds.dir / build.id
    assert gzip.decompress((folder / "designs/c1.json.gz").read_bytes()).startswith(b"{")
    assert b'"design":{' not in (folder / "candidates.json").read_bytes()


async def test_a_later_board_is_found_behind_equal_rejections(tmp_path):
    author = Author(*(candidate(f"c{n}") for n in range(8)))
    author.rejects = {f"c{n}" for n in range(6)}
    builds, build = await make(tmp_path, author)
    assert (build.status, build.best) == ("passed", "c6")
    said = [e.data["message"] for e in builds.events(build.id) if e.type == "log"]
    assert any("first 5 boards break drc_x" in m for m in said)


async def test_shared_cause_and_limit_are_reported(tmp_path):
    author = Author(*(candidate(f"c{n}") for n in range(25)))
    author.rejects = {f"c{n}" for n in range(25)}
    _, build = await make(tmp_path, author)
    assert build.status == "failed"
    assert build.reasons[0].startswith("All 20 boards tried break drc_x")
    assert build.reasons[-1] == "only the best 20 legal boards were tried"


async def test_designs_can_be_read_while_the_build_runs(tmp_path):
    author = Author(candidate("c1"), candidate("bad", legal=False))
    author.hang = asyncio.Event()
    builds = Engine(tmp_path, author.modules()).builds
    build = builds.start(builds.create("a blinky").id)
    await author.hang.wait()
    assert builds.design(build.id, "c1").parts
    assert builds.design(build.id, "bad").parts
    await builds.cancel(build.id)
    assert builds.design(build.id, "bad").parts


def stored(shelf):
    return {p.name.partition(".")[0] for p in shelf.path("x").parent.glob("*")}


def test_shelf_keeps_leaders_and_the_best(tmp_path):
    shelf = DesignShelf(tmp_path / "d", keep=2)
    found = [candidate(f"c{n}", score=s) for n, s in enumerate([10, 5, 40, 30, 20])]
    for n, c in enumerate(found):
        shelf.offer(c, leads=n in (0, 2))
    shelf.offer(candidate("bad", legal=False), leads=False)
    shelf.settle(sorted(found, key=lambda c: -c.score))
    assert shelf.close() == []
    assert stored(shelf) == {"c0", "c2", "c3"}


def test_shelf_serves_a_design_before_it_is_written(tmp_path):
    shelf, gate = DesignShelf(tmp_path / "d"), threading.Event()
    shelf._submit(gate.wait)
    shelf.offer(candidate("c1"), leads=False)
    assert shelf.waiting("c1").parts
    gate.set()
    assert shelf.close() == []
    assert stored(shelf) == {"c1"}


def test_shelf_reports_a_full_disk(tmp_path):
    (tmp_path / "d").write_text("in the way")
    shelf = DesignShelf(tmp_path / "d")
    shelf.offer(candidate("c1"), leads=True)
    assert len(shelf.close()) == 1


async def test_the_author_keeps_datasheets_in_the_workspace(tmp_path):
    author = Author(candidate("c1"))
    builds = Engine(tmp_path, author.modules()).builds
    build = builds.start(builds.create("a blinky").id)
    await builds.wait(build.id)
    assert author.cache == tmp_path.resolve() / ".freppy/cache"
    assert author.cache.is_dir()
