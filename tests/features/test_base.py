import sys

import pytest
import typer

from freppy.engine import Engine
from freppy.features import feature_actions, feature_commands, feature_router, load_features
from freppy.features.base import late


@pytest.fixture
def package(tmp_path, monkeypatch):
    folder = tmp_path / "late_addon"
    folder.mkdir()
    (folder / "__init__.py").write_text("")
    (folder / "work.py").write_text("ACTIONS = {'a': 1}\ndef add(x, y):\n    return x + y\n")
    monkeypatch.syspath_prepend(tmp_path)
    yield "late_addon"
    for name in ("late_addon", "late_addon.work"):
        sys.modules.pop(name, None)


def test_nothing_is_imported_before_the_first_call(package):
    add = late(package, "work:add")
    assert "late_addon.work" not in sys.modules
    assert add(2, 3) == 5


def test_a_plain_value_is_returned_as_is(package):
    assert late(package, "work:ACTIONS")() == {"a": 1}


def test_a_wrong_name_fails_at_the_call(package):
    with pytest.raises(AttributeError):
        late(package, "work:nothing")()


def test_every_own_feature_loads_all_its_parts(tmp_path):
    load_features.cache_clear()
    feature_router(Engine(tmp_path))
    feature_commands(typer.Typer())
    assert feature_actions({})
    assert load_features()[1] == {}
