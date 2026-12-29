import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from freppy.chat.actions import ACTIONS
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.diff import kept
from freppy.features.watch import watcher
from freppy.features.watch.files import copy_to, stamp, watched_files
from freppy.features.watch.watcher import Watch, watches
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


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    for name, value in (("EVERY", 0.02), ("QUIET", 0.06), ("AGAIN", 0.02), ("GIVE_UP", 0.3)):
        monkeypatch.setattr(watcher, name, value)
    kept._kept.clear()
    yield
    kept._kept.clear()


@pytest.fixture
def engine(tmp_path):
    seen = []

    def native(path):
        text = path.read_text()
        seen.append((path, text))
        return [finding("always"), *([finding("far")] if "(at 9 5)" in text else [])]

    made = Engine(tmp_path, Modules(native_checks=native, run_checks=lambda design, facts: []))
    made.seen = seen
    return made


def save(path, text):
    """As KiCad does it: a new file under another name takes the place of the old one."""
    fresh = path.with_name(path.name + "-tmp")
    fresh.write_text(text)
    os.replace(fresh, path)


async def until(watch, done):
    async with asyncio.timeout(5):
        async for state in watch.states():
            if done(state):
                return state


async def test_a_save_shows_what_is_new_and_what_is_gone(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watch = Watch(engine, board, "b.kicad_pcb")
    watch.start()
    first = await until(watch, lambda s: s.checks == 1)
    assert ([f.id for f in first.findings.same], first.findings.new) == (["always"], [])
    save(board, PCB.format(x=9))
    state = await until(watch, lambda s: s.checks == 2)
    assert [f.id for f in state.findings.new] == ["far"]
    assert state.changes == ["R1: moved 4 mm"]
    save(board, PCB.format(x=6))
    state = await until(watch, lambda s: s.checks == 3)
    assert [f.id for f in state.findings.gone] == ["far"]
    await watch.stop()
    assert all(tmp_path not in path.parents for path, _ in engine.seen)
    assert [p.name for p in tmp_path.iterdir()] == ["b.kicad_pcb"]


async def test_a_save_without_a_change_keeps_the_last_news(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watch = Watch(engine, board, "b")
    watch.start()
    await until(watch, lambda s: s.checks == 1)
    save(board, PCB.format(x=9))
    before = await until(watch, lambda s: s.checks == 2 and s.status == "watching")
    save(board, PCB.format(x=9))
    state = await until(watch, lambda s: s.saved > before.saved and s.status == "watching")
    assert state.checks == 2
    assert [f.id for f in state.findings.new] == ["far"]
    await watch.stop()


async def test_a_half_written_file_is_not_checked(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watch = Watch(engine, board, "b")
    watch.start()
    await until(watch, lambda s: s.checks == 1)
    text = PCB.format(x=9)
    board.write_text(text[:-9])
    state = await until(watch, lambda s: s.problem and s.status == "watching")
    assert state.problem == "b.kicad_pcb is not complete"
    assert len(engine.seen) == 1
    board.write_text(text)
    state = await until(watch, lambda s: s.checks == 2 and s.status == "watching")
    assert state.problem is None
    await watch.stop()


async def test_a_file_that_is_gone_for_a_moment(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watch = Watch(engine, board, "b")
    watch.start()
    await until(watch, lambda s: s.checks == 1)
    board.unlink()
    await until(watch, lambda s: s.problem and "not there" in s.problem)
    board.write_text(PCB.format(x=9))
    assert (await until(watch, lambda s: s.checks == 2)).findings.new
    await watch.stop()


def test_lock_and_temporary_files_do_not_count(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    before = stamp(watched_files(board))
    for name in ("~b.kicad_pcb.lck", "_autosave-b.kicad_pcb", "b.kicad_pcb-x7", "b.kicad_prl"):
        (tmp_path / name).write_text("x")
    assert stamp(watched_files(board)) == before
    made, _, why = copy_to(board, tmp_path / "copy")
    assert why is None
    assert [p.name for p in made.parent.iterdir()] == ["b.kicad_pcb"]


def test_a_project_file_that_appears_later_is_noticed(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    files = watched_files(board)
    before = stamp(files)
    (tmp_path / "b.kicad_pro").write_text("{}")
    assert stamp(files) != before


async def test_the_switch_in_the_page(engine, tmp_path):
    (tmp_path / "b.kicad_pcb").write_text(PCB.format(x=5))
    transport = httpx.ASGITransport(app=create_app(engine))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        where = {"design_path": "b.kicad_pcb"}
        assert (await client.get("/api/x/watch/state", params=where)).json()["status"] == "stopped"
        on = await client.post("/api/x/watch/switch", json={**where, "on": True})
        assert on.json()["status"] == "checking"
        watch = watches(engine).get("b.kicad_pcb")
        await until(watch, lambda s: s.checks == 1)
        frames = asyncio.create_task(client.get("/api/x/watch/events", params=where))
        await asyncio.sleep(0.05)
        await client.post("/api/x/watch/switch", json={**where, "on": False})
        sent = [json.loads(x[6:]) for x in (await frames).text.split("\n\n") if x]
        assert (sent[0]["checks"], sent[-1]["status"]) == (1, "stopped")
        outside = await client.post("/api/x/watch/switch", json={"design_path": "/etc", "on": True})
        assert outside.status_code == 400
        assert (await client.get("/api/x/watch/events", params=where)).status_code == 404


async def test_only_a_few_designs_at_once(engine, tmp_path):
    for i in range(5):
        (tmp_path / f"b{i}.kicad_pcb").write_text(PCB.format(x=i))
    known = watches(engine)
    for i in range(4):
        known.start(f"b{i}.kicad_pcb")
    assert known.start("b0.kicad_pcb") is known.get("b0.kicad_pcb")
    with pytest.raises(RuntimeError, match="already"):
        known.start("b4.kicad_pcb")
    for i in range(4):
        await known.stop(f"b{i}.kicad_pcb")


async def test_the_chat_can_switch_it_on_and_off(engine, tmp_path):
    (tmp_path / "b.kicad_pcb").write_text(PCB.format(x=5))
    agent = SimpleNamespace(
        engine=engine, activate=lambda path: None, active_design=lambda: "b.kicad_pcb"
    )
    done = await run_action(agent, "watch_design")
    assert done.targets[0].tab == "x-watch"
    assert watches(engine).get("b.kicad_pcb").active
    await run_action(agent, "watch_design", on=False)
    assert watches(engine).get("b.kicad_pcb") is None


async def test_a_design_that_is_gone_can_be_switched_off(engine, tmp_path):
    known = watches(engine)
    for i in range(4):
        (tmp_path / f"p{i}").mkdir()
        (tmp_path / f"p{i}/p.kicad_pcb").write_text(PCB.format(x=i))
        known.start(f"p{i}/p.kicad_pcb")
    (tmp_path / "p0").rename(tmp_path / "q")
    (tmp_path / "p1/p.kicad_pcb").unlink()
    transport = httpx.ASGITransport(app=create_app(engine))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        for i in (0, 1):
            where = {"design_path": f"p{i}/p.kicad_pcb"}
            state = await until(known.get(where["design_path"]), lambda s: s.gone)
            assert "not there" in state.problem
            seen = (await client.get("/api/x/watch/state", params=where)).json()
            assert (seen["gone"], seen["status"]) == (True, "watching")
        listed = (await client.get("/api/x/watch")).json()
        assert [(s["design_path"], s["gone"]) for s in listed] == [
            ("p0/p.kicad_pcb", True), ("p1/p.kicad_pcb", True),
            ("p2/p.kicad_pcb", False), ("p3/p.kicad_pcb", False),
        ]  # fmt: skip
        body = {"design_path": "q/p.kicad_pcb", "on": True}
        full = await client.post("/api/x/watch/switch", json=body)
        assert full.status_code == 409
        assert "p0/p.kicad_pcb (gone)" in full.json()["detail"]
        off = {"design_path": "./p0/p.kicad_pcb", "on": False}
        assert (await client.post("/api/x/watch/switch", json=off)).json()["status"] == "stopped"
        assert (await client.post("/api/x/watch/switch", json=body)).status_code == 200
        lost = await client.get("/api/x/watch/state", params={"design_path": "p0/p.kicad_pcb"})
        assert lost.status_code == 400
    for name in ("q/p.kicad_pcb", *(f"p{i}/p.kicad_pcb" for i in (1, 2, 3))):
        await known.stop(name)
    assert known.known == {}


async def test_a_design_that_comes_back_is_watched_again(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watch = Watch(engine, board, "b")
    watch.start()
    await until(watch, lambda s: s.checks == 1)
    board.unlink()
    await until(watch, lambda s: s.gone)
    board.write_text(PCB.format(x=9))
    state = await until(watch, lambda s: s.checks == 2 and s.status == "watching")
    assert (state.gone, state.problem) == (False, None)
    await watch.stop()


async def test_a_link_that_points_elsewhere_now_stops_what_it_started(engine, tmp_path):
    for name in ("one", "two"):
        (tmp_path / f"{name}.kicad_pcb").write_text(PCB.format(x=5))
    link = tmp_path / "now.kicad_pcb"
    link.symlink_to(tmp_path / "one.kicad_pcb")
    known = watches(engine)
    known.start("now.kicad_pcb")
    link.unlink()
    link.symlink_to(tmp_path / "two.kicad_pcb")
    await known.stop("now.kicad_pcb")
    assert known.known == {}


async def test_the_chat_can_switch_off_a_design_that_is_gone(engine, tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(PCB.format(x=5))
    watches(engine).start("b.kicad_pcb")
    board.unlink()

    def none(name):
        raise ValueError(f"there is no design {name}")

    agent = SimpleNamespace(engine=engine, activate=none, find_design=none)
    done = await run_action(agent, "watch_design", on=False, design="b.kicad_pcb")
    assert done.summary == "No longer watching b.kicad_pcb"
    assert watches(engine).known == {}


async def test_new_limits_of_the_project_are_checked_at_once(tmp_path):
    def native(path):
        return [finding("always")]

    engine = Engine(tmp_path, Modules(native_checks=native))
    board = tmp_path / "b.kicad_pcb"
    track = '(segment (start 1 9) (end 9 9) (width 0.2) (layer "F.Cu") (net "A")) (gr_rect'
    board.write_text(PCB.format(x=5).replace("(gr_rect", track))
    os.utime(board, (1, 1))
    watch = Watch(engine, board, "b")
    watch.start()
    await until(watch, lambda s: s.checks == 1)
    (tmp_path / "freppy.toml").write_text("[limits]\nmin_track = 0.5\n")
    state = await until(watch, lambda s: s.checks == 2)
    assert {f.rule for f in state.findings.new} == {"house.track"}
    assert state.seconds < 5
    await watch.stop()
