import asyncio
import json
import subprocess
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from freppy.chat.actions import ACTIONS
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.diff import kept
from freppy.features.diff.command import parse_sides
from freppy.models import Finding
from freppy.server import create_app

PCB = (
    '(kicad_pcb (version 20250901) (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) '
    '(footprint "R" (layer "F.Cu") (at {x} 5) (property "Reference" "R1") '
    '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "A"))) '
    '(gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts")))'
)


async def run_action(agent, name, **args):
    action = ACTIONS[name]
    return await action.run(agent, action.args(**args))


def finding(name):
    return Finding(id=name, rule=name, severity="error", title=name, detail="", origin="native")


@pytest.fixture
def modules():
    calls = []

    def native(path):
        calls.append(path)
        return [finding("both"), finding("moved" if "(at 9 5)" in path.read_text() else "old")]

    kept._kept.clear()
    made = Modules(native_checks=native, run_checks=lambda design, facts: [])
    made.calls = calls
    yield made
    kept._kept.clear()


@pytest.fixture
def work(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", "-C", str(tmp_path), *args],
            check=True, capture_output=True,
        )  # fmt: skip

    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "first")
    board.write_text(PCB.format(x=9))
    return tmp_path


def ask(engine, method, path, body=None):
    async def go():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return await client.request(method, f"/api/x/diff{path}", json=body)

    return asyncio.run(go())


NOW = {"design_path": "b.kicad_pcb"}
SIDES = {"a": {**NOW, "revision": "HEAD"}, "b": NOW}


def test_the_page_gets_changes_and_findings(work, modules):
    engine = Engine(work, modules)
    listed = ask(engine, "GET", "/revisions?design_path=b.kicad_pcb").json()
    assert [c["subject"] for c in listed["commits"]] == ["first"]
    pair = ask(engine, "POST", "/compare", SIDES).json()
    assert [(c["name"], c["what"]) for c in pair["comparison"]["changes"]] == [("R1", ["moved"])]
    assert pair["before"]["parts"][0]["placement"]["x"] == 5
    found = ask(engine, "POST", "/findings", SIDES).json()
    assert [[f["id"] for f in found[k]] for k in ("new", "gone", "same")] == [
        ["moved"], ["old"], ["both"],
    ]  # fmt: skip
    count = len(modules.calls)
    ask(engine, "POST", "/findings", SIDES)
    assert len(modules.calls) == count


def test_a_path_outside_the_workspace_is_refused(work, modules, tmp_path_factory):
    other = tmp_path_factory.mktemp("other") / "x.kicad_pcb"
    other.write_text(PCB.format(x=1))
    engine = Engine(work, modules)
    for path in (str(other), "../x.kicad_pcb", ".freppy/x.kicad_pcb"):
        for revision in (None, "HEAD"):
            side = {"design_path": path, "revision": revision}
            answer = ask(engine, "POST", "/compare", {"a": side, "b": NOW})
            assert answer.status_code == 400, (path, revision)


def test_a_folder_without_git_says_so(tmp_path, modules):
    (tmp_path / "b.kicad_pcb").write_text(PCB.format(x=5))
    listed = ask(Engine(tmp_path, modules), "GET", "/revisions?design_path=b.kicad_pcb").json()
    assert listed == {"commits": [], "why": "b.kicad_pcb is not in a git repository"}


def test_the_command(work, modules, monkeypatch):
    from freppy import cli

    monkeypatch.setattr(cli, "make_engine", lambda root: Engine(root, modules))
    run = CliRunner().invoke
    where = ["-w", str(work)]
    done = run(cli.app, ["diff", "b.kicad_pcb", *where])
    assert done.exit_code == 0, done.output
    assert "R1: moved 4 mm" in done.output
    done = run(cli.app, ["diff", "HEAD", "b.kicad_pcb", "--json", "--exit-code", *where])
    assert done.exit_code == 1
    assert json.loads(done.stdout)["changes"][0]["name"] == "R1"
    done = run(cli.app, ["diff", "HEAD:b.kicad_pcb", "HEAD:b.kicad_pcb", "--exit-code", *where])
    assert done.exit_code == 0, done.output
    done = run(cli.app, ["diff", "--exit-code", "nowhere", "b.kicad_pcb", *where])
    assert done.exit_code == 2


def agent_for(engine):
    seen = []
    return SimpleNamespace(
        engine=engine, seen=seen, activate=seen.append,
        active_design=lambda: "b.kicad_pcb", find_design=lambda name: name,
    )  # fmt: skip


async def test_the_chat_says_what_changed_since_the_last_commit(work, modules):
    agent = agent_for(Engine(work, modules))
    done = await run_action(agent, "compare_versions")
    assert done.data["changes"] == ["R1: moved 4 mm"]
    assert [len(done.data[k]) for k in ("new_findings", "gone_findings")] == [1, 1]
    assert (done.targets[0].tab, agent.seen) == ("x-diff", ["b.kicad_pcb"])


def test_a_build_needs_the_name_of_a_layout(work, modules):
    with pytest.raises(ValueError, match="LAYOUT"):
        parse_sides(Engine(work, modules), "build:x", "build:y")
