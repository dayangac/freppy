import os

import pytest

from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.diff import kept
from freppy.features.diff.kept import kept_findings
from freppy.features.diff.sources import Loaded, load_file
from freppy.models import Finding, Machine

PCB = (
    '(kicad_pcb (version 20250901) (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) '
    '(segment (start 1 {y}) (end 9 {y}) (width 0.2) (layer "F.Cu") (net "A")) '
    '(gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts")))'
)


@pytest.fixture(autouse=True)
def empty():
    kept._kept.clear()
    yield
    kept._kept.clear()


@pytest.fixture
def work(tmp_path):
    (tmp_path / "b.kicad_pcb").write_text(PCB.format(y=5))
    calls = []

    def native(path):
        calls.append(path.read_text())
        rule = f"call{len(calls)}"
        return [
            Finding(id=rule, rule=rule, severity="error", title="t", detail="", origin="native")
        ]

    engine = Engine(tmp_path, Modules(native_checks=native))
    engine.calls = calls
    return engine


def rules(engine):
    side = load_file(engine, engine.root / "b.kicad_pcb", "b")
    return {f.rule for f in kept_findings(engine, side)[0]}


def test_the_same_files_are_checked_once(work):
    rules(work)
    rules(work)
    assert len(work.calls) == 1


def test_new_limits_of_the_project_are_seen(work):
    assert "house.track" not in rules(work)
    (work.root / "freppy.toml").write_text("[limits]\nmin_track = 0.5\n")
    assert "house.track" in rules(work)
    (work.root / "freppy.toml").unlink()
    assert "house.track" not in rules(work)
    assert len(work.calls) == 2


def test_two_workspaces_with_other_limits(work, tmp_path):
    rules(work)
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "freppy.toml").write_text("[limits]\nmin_track = 0.5\n")
    other = Engine(inner, work.modules)
    side = load_file(other, tmp_path / "b.kicad_pcb", "b")
    assert "house.track" in {f.rule for f in kept_findings(other, side)[0]}


def test_another_kicad_checks_again(work, monkeypatch, tmp_path):
    cli = tmp_path / "kicad-cli"
    cli.write_text("#!/bin/sh\necho 9.0.1\n")
    cli.chmod(0o755)
    monkeypatch.setenv("KICAD_CLI", str(cli))
    rules(work)
    cli.write_text("#!/bin/sh\necho 9.0.22\n")
    rules(work)
    assert len(work.calls) == 2


def test_another_library_table_of_the_user_checks_again(work, monkeypatch, tmp_path):
    cli, config = tmp_path / "kicad-cli", tmp_path / "config"
    cli.write_text("#!/bin/sh\necho 9.0.1\n")
    cli.chmod(0o755)
    (config / "9.0").mkdir(parents=True)
    monkeypatch.setenv("KICAD_CLI", str(cli))
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(config))
    rules(work)
    (config / "9.0/fp-lib-table").write_text("(fp_lib_table)")
    rules(work)
    # Window sizes and the like change all the time and decide nothing.
    (config / "9.0/kicad_common.json").write_text('{"appearance": {"icons": 2}}')
    rules(work)
    assert len(work.calls) == 2


def test_a_board_without_a_file_follows_its_machine(work):
    design = load_file(work, work.root / "b.kicad_pcb", "b").design
    machine = Machine(name="m", kind="fab", max_layers=2, min_track=0.1, min_gap=0.1, min_drill=0.2)
    keys = {
        kept.digest_of(work, Loaded("b", design, machine=m))
        for m in (machine, machine.model_copy(update={"min_track": 0.2}))
    }
    assert len(keys) == 2


def test_a_save_between_reading_and_checking_is_not_kept(work):
    board = work.root / "b.kicad_pcb"
    side = load_file(work, board, "b")
    fresh = board.with_name("fresh")
    fresh.write_text(PCB.format(y=6))
    os.replace(fresh, board)
    kept_findings(work, side)
    rules(work)
    assert len(work.calls) == 2
