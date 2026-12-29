import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parents[2]
for name in ("engine", "chat", "author"):
    sys.path.insert(0, str(TESTS / name))


@pytest.fixture(autouse=True)
def own_folders(tmp_path, monkeypatch):
    """No test may touch the real settings or the real cache of the user."""
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "user-cache"))
    monkeypatch.setenv("FREPPY_CONFIG", str(tmp_path / "user-config"))
