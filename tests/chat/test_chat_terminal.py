import pytest
import typer
from chat_helpers import Desk, step
from engine_helpers import World, connect
from typer.testing import CliRunner

from freppy import cli
from freppy.chat import terminal


@pytest.fixture
def talk(tmp_path, monkeypatch):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")

    def run(desk, script):
        app = typer.Typer()
        app.command()(terminal.chat)
        monkeypatch.setattr(cli, "make_engine", lambda root: desk.engine)

        async def read_line():
            entry = next(script, "")
            if isinstance(entry, tuple):
                ready, entry = entry
                await ready()
            return entry

        monkeypatch.setattr(cli, "read_line", read_line)
        return CliRunner().invoke(app, [str(tmp_path)])

    return run


def test_a_plain_conversation(tmp_path, talk):
    desk = Desk(tmp_path, [step("One\x1b[2J design.")])
    done = talk(desk, iter(["\n", "what is here\n"]))
    assert done.exit_code == 0, done.output
    assert "One [2J design." in done.output and "\x1b" not in done.output
    assert "--resume" in done.output


@pytest.mark.parametrize(("word", "outcome"), [("/approve", "accepted"), ("/reject", "rejected")])
def test_a_repair_is_decided_by_a_command(tmp_path, talk, word, outcome):
    check = step("", ("check_design", {"design": "tiny"}))
    desk = Desk(
        tmp_path, [check, step("Look."), step("Finished.")], world=World(check_fix=connect())
    )

    async def waiting():
        [chat] = terminal.Chats(desk.engine).listing()
        await desk.settle_run(chat.id)

    done = talk(desk, iter(["check tiny\n", (waiting, f"{word}\n")]))
    assert "Proposed repair: Tie EN high" in done.output, done.output
    assert "Finished." in done.output
    [run] = desk.engine.list_runs()
    assert run.repairs[0].outcome == outcome


def test_unknown_commands_and_wrong_folder(tmp_path, talk):
    done = talk(Desk(tmp_path, []), iter(["/approve\n", "/what\n", "/quit\n"]))
    assert "No repair waits" in done.output and done.output.count("/quit leaves") == 2
