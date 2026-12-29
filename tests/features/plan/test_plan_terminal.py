import asyncio

import pytest
import typer
from chat_helpers import step
from plan_helpers import Planned, reply
from test_plan_flow import BUILD
from typer.testing import CliRunner

from freppy import cli
from freppy.chat import terminal
from freppy.features.plan.edits import EDITS, edit
from freppy.features.plan.store import Plans


@pytest.fixture
def talk(tmp_path, monkeypatch):
    """Types lines into the terminal chat; a function among them runs once the chat is at rest."""

    def run(d, *lines, options=()):
        app = typer.Typer()
        app.command()(terminal.chat)
        monkeypatch.setattr(cli, "make_engine", lambda root: d.engine)
        made = []

        class Mine(terminal.Chats):
            def __init__(self, engine):
                super().__init__(engine)
                made.append(self)

        monkeypatch.setattr(terminal, "Chats", Mine)
        d.chats, script = None, iter(lines)

        async def read_line():
            d.chats = made[0]
            for chat in d.chats.listing():
                await d.settle(chat.id)
            # The user reads before typing.
            await asyncio.sleep(0.05)
            entry = next(script, "")
            while callable(entry):
                entry()
                entry = next(script, "")
            return entry and entry + "\n"

        monkeypatch.setattr(cli, "read_line", read_line)
        done = CliRunner().invoke(app, [str(tmp_path), *options])
        assert done.exit_code == 0, done.output
        return done.output

    return run


def plans(d):
    root = Plans(d.engine.root)
    # Two ids of the same second sort at random.
    return sorted((root.get(p.stem) for p in root.dir.glob("*.json")), key=lambda p: p.created)


def test_the_plan_is_shown_and_one_command_builds_it(desk, talk):
    d = desk(step("Starting the build.", BUILD), step("The board is ready."))
    text = talk(d, "Build a splitter", "/build", "/build")
    for part in ("Splitter", "12 V input", "3 A (you said)", "2 copper layers", "J1", "No fuse",
                 "Usually about $", "Stops at $", "/build", "/no"):  # fmt: skip
        assert part in text, (part, text)
    assert "press Build this" not in text and "until you type /build" in text
    assert "The board is ready." in text and "already built" in text
    [plan] = plans(d)
    assert plan.build_id and len(d.author.approved) == 1 and d.consents == d.consents[:1]


def test_no_puts_the_plan_aside(desk, talk):
    d = desk(step("", BUILD))
    text = talk(d, "Build a splitter", "/no", "/build")
    assert "Put aside" in text and "was put aside" in text
    assert plans(d)[0].status == "declined" and d.author.approved == []


def test_the_plan_that_was_shown_last_is_built(desk, talk):
    d = desk(step("", BUILD), step("", BUILD), step("done"))
    talk(d, "Build a splitter", "Another one", "/build")
    assert [bool(p.build_id) for p in plans(d)] == [False, True]


def test_a_plan_changed_on_the_page_is_shown_again_first(desk, talk):
    d = desk(step("", BUILD), step("done"))

    def change():
        [plan] = plans(d)
        more = EDITS.validate_python([{"line": "supply", "id": "s1", "amps": 5}])
        Plans(d.engine.root).save(edit(plan, more))
        d.calls = len(d.author.approved)

    text = talk(d, "Build a splitter", change, "/build", "/build")
    assert "changed" in text and "5 A (you said)" in text
    assert d.author.approved[0]["supplies"][0]["amps"] == 5 and len(d.author.approved) == 1


def test_commands_without_a_plan_do_nothing(desk, talk):
    text = talk(desk(), "/build", "/no")
    assert text.count("No plan was shown") == 2


def test_a_resumed_chat_shows_its_open_plan(desk, talk):
    d = desk(step("", BUILD), step("done"))
    talk(d, "Build a splitter")
    [chat] = d.chats.listing()
    assert "12 V input" in talk(d, "/build", options=["--resume", chat.id])
    assert plans(d)[0].build_id


def test_control_codes_in_a_plan_do_not_reach_the_terminal(desk, talk):
    d = desk(step("", BUILD), author=Planned(first=reply(title="Spl\x1b[2Jitter", assumptions=["a\x1b]0;x"])))
    text = talk(d, "Build a splitter")
    assert "\x1b" not in text and "Spl" in text


def test_a_plan_that_cannot_be_built_says_so(desk, talk):
    d = desk(step("", BUILD), author=Planned(first=reply(impossible="Too small for the terminals")))
    text = talk(d, "Build a splitter", "/build")
    assert "Cannot be built" in text and "Too small" in text and d.author.approved == []
