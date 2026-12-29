import asyncio
import shutil

import pytest
from build_helpers import Author, candidate

from freppy.engine import Conflict, Engine, NotFound
from freppy.engine.outlines import Impossible, crosses_itself
from freppy.models import BuildConfig, Outline

CIRCLE = Outline(shape="circle", width=40)
SQUARE = [(0, 0), (10, 0), (10, 10), (0, 10)]


async def made(root, author=None, **config):
    author = author or Author(candidate("c1"), candidate("c2"))
    builds = Engine(root, author.modules()).builds
    build = builds.start(builds.create("a blinky", BuildConfig(**config)).id)
    return author, builds, await builds.wait(build.id)


async def test_edge_and_layers_reach_the_author(tmp_path):
    author, _, build = await made(tmp_path, outline=CIRCLE, layers=1)
    assert author.shapes == [(CIRCLE, 1)]
    assert (build.config.outline, build.config.layers, build.status) == (CIRCLE, 1, "passed")


async def test_a_relayout_uses_no_model_and_keeps_the_rest(tmp_path):
    author, builds, old = await made(tmp_path, layers=1, candidates=3, seed=5)
    calls = len(author.worker.calls)
    new = builds.relayout(old.id, outline=CIRCLE, layers=None)
    assert (new.parent, new.spec, new.config.layers) == (old.id, "a blinky", 1)
    builds.start(new.id)
    new = await builds.wait(new.id)
    assert (new.status, new.best, new.parent, new.usage.cost_usd) == ("passed", "c1", old.id, 0)
    assert author.relaid == [({"circuit": "a blinky"}, "m", CIRCLE, 1, 3)]
    assert (len(author.worker.calls), len(author.calls)) == (calls, 1)
    types = [e.type for e in builds.events(new.id)]
    assert types[0] == "run_started" and types[-1] == "run_finished" and "author" in types
    assert builds.get(old.id).config.outline is None
    assert builds.board(new.id).exists()


async def test_a_relayout_can_be_laid_out_again_without_its_parent(tmp_path):
    _, builds, old = await made(tmp_path)
    new = builds.relayout(old.id, outline=CIRCLE)
    shutil.rmtree(builds.dir / old.id)
    builds.start(new.id)
    await builds.wait(new.id)
    last = builds.relayout(new.id, layers=1)
    assert (last.parent, last.config.outline, last.config.layers) == (new.id, CIRCLE, 1)


async def test_stop_cancel_and_resume_a_relayout(tmp_path):
    author, builds, old = await made(tmp_path)
    author.hang = asyncio.Event()
    new = builds.relayout(old.id, outline=CIRCLE)
    builds.start(new.id)
    await author.hang.wait()
    with pytest.raises(Conflict):
        builds.relayout(new.id, layers=1)
    assert (await builds.cancel(new.id)).status == "cancelled"
    author.hang = asyncio.Event()
    builds.start(new.id)
    await author.hang.wait()
    builds.stop(new.id)
    done = await builds.wait(new.id)
    assert (done.status, done.best, done.parent) == ("passed", "c1", old.id)
    assert author.relaid[0] == author.relaid[1]


async def test_a_restarted_build_drops_its_old_circuit(tmp_path):
    author, builds, old = await made(tmp_path)
    author.plan = None
    builds.start(old.id)
    await builds.wait(old.id)
    with pytest.raises(Conflict, match="no saved circuit"):
        builds.relayout(old.id, layers=1)
    with pytest.raises(NotFound):
        builds.relayout("20260101-000000-abcdef")


async def test_what_nobody_can_make_is_refused(tmp_path):
    _, builds, old = await made(tmp_path)
    knot = Outline(shape="polygon", points=[(0, 0), (10, 10), (10, 0), (0, 10)])
    for bad in ({"layers": 4}, {"outline": knot}):
        with pytest.raises(Impossible):
            builds.create("a blinky", BuildConfig(**bad))
        with pytest.raises(Impossible):
            builds.relayout(old.id, **bad)
    assert len(builds.listing()) == 1


@pytest.mark.parametrize(
    ("points", "bad"),
    [
        (SQUARE, False),
        (SQUARE[::-1], False),
        ([(0, 0), (5, 0), (10, 0), (10, 10)], False),
        ([(0, 0), (10, 0), (10, 10), (5, 2), (0, 10)], False),
        ([*SQUARE, (0, 0)], True),
        ([(0, 0), (10, 0), (5, 0), (5, 10)], True),
        ([(0, 0), (10, 0), (10, 10), (5, 0), (0, 10)], True),
        ([(0, 0), (10, 0), (0, 0)], True),
    ],
)
def test_polygons(points, bad):
    assert crosses_itself(points) is bad
