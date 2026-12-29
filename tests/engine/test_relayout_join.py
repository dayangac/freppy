import json
import sys
from functools import partial
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "author"))

import author_fakes as f

from freppy import author, export
from freppy.engine import Engine, Modules
from freppy.models import BuildConfig, Outline
from freppy.review import FakeWorker

CIRCLE = Outline(shape="circle", width=36)


@pytest.fixture
def bench(tmp_path):
    """The real author and exporter on a scripted model, without KiCad."""
    worker = FakeWorker(f.replies())
    tools = {"toolkit": f.toolkit(), "jobs": 0}
    modules = Modules(
        build=partial(author.build, **tools),
        relayout=partial(author.relayout, **tools),
        get_machine=lambda name: f.MACHINE,
        make_worker=lambda config: worker,
        write_kicad_pcb=export.write_kicad_pcb,
        native_checks=lambda path: [],
    )
    modules.kicad = lambda: True
    return Engine(tmp_path, modules).builds, worker


async def done(builds, build):
    builds.start(build.id)
    return await builds.wait(build.id)


async def first(builds, **config):
    build = await done(builds, builds.create(f.SPEC_TEXT, BuildConfig(**config)))
    assert build.status == "passed", (build.error, build.reasons)
    return build


async def test_the_saved_circuit_is_laid_out_again(bench):
    builds, worker = bench
    old = await first(builds)
    calls = len(worker.calls)
    assert builds.edge(old.id).shape == "rect"
    plan = json.loads((builds.dir / old.id / "plan.json").read_text())
    new = await done(builds, builds.relayout(old.id, outline=CIRCLE))
    assert (new.status, new.usage.cost_usd, len(worker.calls)) == ("passed", 0, calls)
    assert builds.shape(new.id) == CIRCLE
    assert builds.board(new.id).read_text().startswith("(kicad_pcb")
    events = [e.data for e in builds.events(new.id) if e.type == "author"]
    [edge] = [e for e in events if e["type"] == "board"]
    assert (edge["outline"]["shape"], edge["layers"]) == ("circle", 2)
    assert not [e for e in events if e["type"].startswith("model_") or e["type"] == "netlist"]

    refs = [p["ref"] for p in plan["plan"]["parts"]]
    design = builds.design(new.id, new.best)
    assert sorted(p.ref for p in design.parts) == sorted(refs)

    last = await done(builds, builds.relayout(new.id, candidates=2))
    assert (last.parent, builds.shape(last.id)) == (new.id, CIRCLE)


async def test_a_resumed_layout_gives_the_same_board(bench):
    builds, _ = bench
    old = await first(builds)
    new = await done(builds, builds.relayout(old.id, outline=CIRCLE))
    before = builds.design(new.id, new.best)
    again = await done(builds, new)
    assert builds.design(again.id, again.best) == before


async def test_a_board_that_is_too_small_fails_with_the_reason(bench):
    builds, _ = bench
    old = await first(builds)
    new = await done(builds, builds.relayout(old.id, outline=Outline(shape="rect", width=3, height=3)))
    assert new.status == "failed" and new.reasons


async def test_a_damaged_circuit_is_an_error_and_not_a_crash(bench):
    builds, _ = bench
    old = await first(builds)
    (builds.dir / old.id / "plan.json").write_text('{"version": 1}')
    new = await done(builds, builds.relayout(old.id, outline=CIRCLE))
    assert new.status == "error" and "saved plan" in new.error
