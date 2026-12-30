import importlib.util
import os
import sys
import types
from pathlib import Path

import httpx
import pytest

from freppy.engine import Engine
from freppy.server import app as server

ROOT = Path(__file__).parents[2]


@pytest.fixture
def build(monkeypatch):
    """The build hook without hatchling, which only a build has."""
    name = "hatchling.builders.hooks.plugin.interface"
    parts = name.split(".")
    for i in range(1, len(parts) + 1):
        monkeypatch.setitem(sys.modules, ".".join(parts[:i]), types.ModuleType(parts[i - 1]))
    sys.modules[name].BuildHookInterface = object
    spec = importlib.util.spec_from_file_location("hatch_build", ROOT / "hatch_build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "gui/src").mkdir(parents=True)
    (tmp_path / "gui/src/main.tsx").write_text("1")
    return tmp_path


def make_page(root, *, age=0):
    dist = root / "gui/dist"
    dist.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "licences.txt"):
        (dist / name).write_text("x")
        at = (dist / name).stat().st_mtime + 100 - age
        os.utime(dist / name, (at, at))


def test_a_finished_page_is_used_as_it_is(build, tree, monkeypatch):
    make_page(tree)
    monkeypatch.setattr(build, "run", lambda *a: pytest.fail("built again"))
    assert build.built_page(tree) == tree / "gui/dist"


@pytest.mark.parametrize("old", [False, True])
def test_a_missing_or_old_page_is_built(build, tree, monkeypatch, old):
    if old:
        make_page(tree, age=1000)
    monkeypatch.setattr(build.shutil, "which", lambda name: name)
    calls = []

    def run(npm, *words, folder):
        calls.append(words)
        if words[0] == "run":
            make_page(tree)

    monkeypatch.setattr(build, "run", run)
    assert build.built_page(tree) == tree / "gui/dist"
    assert calls == [("ci",), ("run", "build")]


def test_no_wheel_without_a_page(build, tree, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Install Node"):
        build.built_page(tree)


def test_a_source_archive_without_its_page_is_refused(build, tmp_path):
    with pytest.raises(RuntimeError, match="no built page"):
        build.built_page(tmp_path)


def test_a_failed_page_build_stops_the_wheel(build, tree, monkeypatch):
    monkeypatch.setattr(build.shutil, "which", lambda name: name)
    monkeypatch.setattr(build, "run", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="no built page"):
        build.built_page(tree)


def test_an_install_finds_its_own_page_and_a_checkout_the_built_one(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "PACKED", tmp_path / "page")
    assert server.page_folder() == server.REPO / "gui" / "dist"
    (tmp_path / "page").mkdir()
    (tmp_path / "page/index.html").write_text("<p>packed</p>")
    assert server.page_folder() == tmp_path / "page"


async def test_the_packed_page_is_served(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "PACKED", tmp_path)
    (tmp_path / "index.html").write_text("<p>packed</p>")
    transport = httpx.ASGITransport(server.create_app(Engine(tmp_path)))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http:
        assert (await http.get("/")).text == "<p>packed</p>"
