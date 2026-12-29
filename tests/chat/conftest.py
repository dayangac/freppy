import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "engine"))

from chat_helpers import Desk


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
    return folder
