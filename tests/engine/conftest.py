import asyncio

import pytest
from engine_helpers import World

from freppy.engine import Engine
from freppy.models import RunConfig


@pytest.fixture
def bench(tmp_path):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")
    return Bench(tmp_path)


class Bench:
    def __init__(self, root):
        self.root = root

    def engine(self, world=None):
        self.world = world or World()
        return Engine(self.root, self.world.modules())

    async def run(self, world, **config):
        engine = self.engine(world)
        run = engine.create_run(
            "tiny.kicad_sch", RunConfig(**({"require_approval": False} | config))
        )
        engine.start(run.id)
        return engine, await engine.wait(run.id)


@pytest.fixture
def until():
    async def wait(check, timeout=3):
        async with asyncio.timeout(timeout):
            while not check():
                await asyncio.sleep(0.005)

    return wait


@pytest.fixture(autouse=True)
def user_cache_folder(tmp_path, monkeypatch):
    """No test may touch the real cache of the user."""
    folder = tmp_path / "user-cache"
    monkeypatch.setenv("FREPPY_CACHE", str(folder))
    return folder
