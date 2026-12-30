import asyncio
import shutil

import pytest
from typer.testing import CliRunner

from freppy import needs
from freppy.cli import app
from freppy.features.workers import health
from freppy.features.workers import kicad as kicad_state
from freppy.features.workers.settings import Endpoint, Settings
from freppy.models import RunConfig, WorkerChoice


@pytest.fixture(autouse=True)
def bare(tmp_path, monkeypatch):
    """A computer with no KiCad and no model program."""
    monkeypatch.setenv("FREPPY_CONFIG", str(tmp_path / "config"))
    monkeypatch.setenv("KICAD_CLI", str(tmp_path / "missing"))
    monkeypatch.setattr(shutil, "which", lambda name, **_: None)
    monkeypatch.setattr(health, "_seen", {})
    monkeypatch.chdir(tmp_path)


def ask(chosen="claude-cli", states=None, settings=None):
    if states is None:
        states = asyncio.run(health.list_workers(settings or Settings()))
    return asyncio.run(needs.find_needs({chosen}, states))


def state(**more):
    base = {"worker": "claude-cli", "title": "Its title", "kind": "program", "model_runs": "internet"}
    return health.WorkerState(**base | more)


@pytest.fixture
def kicad(monkeypatch, tmp_path):
    cli = tmp_path / "kicad-cli"
    cli.touch()
    monkeypatch.setenv("KICAD_CLI", str(cli))

    def install(version="9.0.7"):
        monkeypatch.setattr(kicad_state, "kicad_version", lambda path: version)

    install()
    return install


def test_a_bare_computer_is_told_both_and_what_works():
    found = ask()
    assert len(found) == 2 and found[0].name == "KiCad"
    assert all(n.problem and n.works and n.steps for n in found)
    assert "https://www.kicad.org/download/" in " ".join(found[0].steps)


def test_nothing_is_said_when_nothing_is_missing(kicad):
    assert ask(states=[state(signed_in=True)]) == []


def test_a_program_that_did_not_answer_is_named_but_stops_nothing(kicad):
    (found,) = ask(states=[state(reachable=False, problem="No answer.")])
    assert "No answer." in found.problem and not found.blocks


def test_an_old_kicad_is_named(kicad):
    kicad("7.0.4")
    (found,) = ask(states=[state()])
    assert "newer" in found.problem and not found.blocks


@pytest.mark.parametrize("key", ["LAB_KEY", None])
def test_only_the_chosen_model_is_asked_for(kicad, key):
    lab = Endpoint(address="https://lab.example/v1", key_env=key)
    found = ask("http:lab", settings=Settings(endpoints={"lab": lab}))
    assert [n.name for n in found] == (["lab"] if key else [])
    assert all("LAB_KEY" in n.problem for n in found)


def test_signing_in_is_left_to_the_program(kicad):
    (found,) = ask(states=[state(signed_in=False)])
    assert "claude auth login" in " ".join(found.steps)
    assert not any("Install" in step for step in found.steps)


def test_a_program_without_a_sign_in_gets_a_message_too(kicad):
    (found,) = ask("agy-cli", [state(worker="agy-cli", installed=False)])
    assert "agy" in found.problem and found.steps


def test_a_program_that_is_switched_off_says_where_to_switch_it_on(kicad):
    (found,) = ask("agy-cli", [state(worker="agy-cli", off="It is off.", problem="It is off.")])
    assert "It is off." in found.problem and found.blocks
    assert "Switch it on" in found.steps[0]


def test_a_job_asks_for_its_own_models(kicad, capsys):
    config = RunConfig(worker="http:a", jobs={"facts": WorkerChoice(worker="codex-cli", model="m")})
    assert len(asyncio.run(needs.say_needs(config))) == 1
    assert "codex login" in capsys.readouterr().err


def test_unreadable_settings_do_not_stop_the_start(tmp_path, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/workers.json").write_text("{")
    assert asyncio.run(needs.say_needs()) == []
    assert "error" in capsys.readouterr().err


def test_a_build_without_a_model_is_not_started(tmp_path):
    done = CliRunner().invoke(app, ["build", "a lamp"])
    assert done.exit_code == 2
    assert "Missing: KiCad" in done.output and "nothing was started" in done.output
    assert not list(tmp_path.glob(".freppy/builds/*"))


def test_a_check_says_what_is_missing_and_does_the_rest(tmp_path):
    (tmp_path / "b.kicad_pcb").write_text('(kicad_pcb (version 20241229) (generator "x"))')
    done = CliRunner().invoke(app, ["check", "b.kicad_pcb"])
    assert done.output.count("\nMissing: ") == 2
    assert "ingest" in done.output and done.exit_code == 2
