import pytest
from build_helpers import Author, candidate
from test_layout import FAB

from freppy.engine import Engine
from freppy.features.diff import kept
from freppy.features.diff.sources import Side, compare_sides, opened


@pytest.fixture
def no_memory():
    kept._kept.clear()
    yield
    kept._kept.clear()


async def test_each_layout_is_checked_by_the_limits_it_was_built_for(tmp_path, no_memory):
    author, used = Author(candidate("c1")), []
    modules = author.modules()

    def write(design, path, machine=None):
        used.append(machine.name)
        return author.write(design, path, machine)

    modules.write_kicad_pcb = write
    modules.get_machine = lambda name: FAB.model_copy(update={"name": name})
    engine = Engine(tmp_path, modules)
    old = engine.builds.create("a blinky")
    old = await engine.builds.wait(engine.builds.start(old.id).id)
    new = engine.builds.relayout(old.id, machine="loose")
    await engine.builds.wait(engine.builds.start(new.id).id)
    used.clear()
    a, b = (Side(build_id=x.id, candidate_id="c1") for x in (old, new))
    async with opened(engine, a) as before, opened(engine, b) as after:
        await compare_sides(engine, before, after)
    assert sorted(used) == sorted([old.config.machine, "loose"])
