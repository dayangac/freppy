import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "engine"))

from engine_helpers import World

from freppy.engine import Engine
from freppy.models import Run
from freppy.server import create_app

HOST = "http://127.0.0.1:8000"


class Api:
    def __init__(self, root, world, **options):
        self.world = world
        self.engine = Engine(root, world.modules())
        self.app = create_app(self.engine, dist=root / "dist", **options)
        transport = httpx.ASGITransport(self.app, raise_app_exceptions=False)
        self.http = httpx.AsyncClient(transport=transport, base_url=HOST)

    async def start(self, **config):
        body = {"design_path": "tiny.kicad_sch", "config": config}
        reply = await self.http.post("/api/runs", json=body)
        assert reply.status_code == 200, reply.text
        return Run.model_validate(reply.json()).id


@pytest.fixture
def api(tmp_path):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")
    return lambda world=None, **options: Api(tmp_path, world or World(), **options)


@pytest.fixture(autouse=True)
def user_cache_folder(tmp_path, monkeypatch):
    """No test may touch the real cache of the user."""
    folder = tmp_path / "user-cache"
    monkeypatch.setenv("FREPPY_CACHE", str(folder))
    return folder
