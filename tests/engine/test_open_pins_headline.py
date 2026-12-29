from build_helpers import Author, candidate
from typer.testing import CliRunner

from freppy import cli
from freppy.chat.describe import build_outcome
from freppy.engine import Engine
from freppy.models import Finding, Severity

OPEN = Finding(id="u", rule="author.unnamed-pins", severity=Severity.warning,
               title="Nobody knows what pins 3 and 4 of K1 (X) do", detail="Compare them.")  # fmt: skip


def run(tmp_path, monkeypatch, *findings):
    board = candidate("c1")
    board.findings = [*board.findings, *findings]
    engine = Engine(tmp_path, Author(board).modules())
    monkeypatch.setattr(cli, "make_engine", lambda _: engine)
    said = CliRunner().invoke(cli.app, ["build", "a relay board"]).output
    return said, engine.builds.get(engine.builds.listing()[0].id)


def test_a_pass_with_unknown_pins_says_so_in_its_first_line(tmp_path, monkeypatch):
    said, build = run(tmp_path, monkeypatch, OPEN)
    [head] = [x for x in said.splitlines() if x.startswith("PASSED")]
    assert "BUT THE FUNCTION OF SOME PINS IS NOT KNOWN" in head and OPEN.title in said
    assert build.status == "passed" and OPEN.title in build.reasons[0]
    assert OPEN.title in build_outcome(build)


def test_a_pass_without_them_stays_plain(tmp_path, monkeypatch):
    said, build = run(tmp_path, monkeypatch)
    assert "\nPASSED: 1 legal" in said and build.reasons == []
    assert "not known" not in build_outcome(build)
