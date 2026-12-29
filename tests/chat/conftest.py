import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "engine"))

from chat_helpers import Desk

from freppy.features.plan.store import PlanSettings, save_settings


@pytest.fixture
def desk(tmp_path):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")
    made = []

    def make(*steps, **options):
        made.append(Desk(tmp_path, list(steps), **options))
        return made[-1]

    return make


@pytest.fixture(autouse=True)
def user_cache_folder(tmp_path, monkeypatch):
    """No test may touch the real cache of the user."""
    folder = tmp_path / "user-cache"
    monkeypatch.setenv("FREPPY_CACHE", str(folder))
    monkeypatch.setenv("FREPPY_CONFIG", str(tmp_path / "user-config"))
    # Most tests here are about builds, not about the plan before one.
    save_settings(PlanSettings(ask=False))
    return folder
