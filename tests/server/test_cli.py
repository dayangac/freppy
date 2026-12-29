import json

import pytest
from engine_helpers import World, connect, design
from typer.testing import CliRunner

from freppy import cli
from freppy.engine import Engine


@pytest.fixture
def call(tmp_path, monkeypatch):
    (tmp_path / "tiny.kicad_sch").write_text("(kicad_sch)")
    monkeypatch.chdir(tmp_path)

    def run(world, *args):
        monkeypatch.setattr(cli, "make_engine", lambda root: Engine(root, world.modules()))
        return CliRunner().invoke(cli.app, [str(a) for a in args])

    return run


def test_exit_codes(call):
    assert call(World(design=design(en="VCC")), "check", "tiny.kicad_sch").exit_code == 0
    assert call(World(), "check", "tiny.kicad_sch", "--no-repair").exit_code == 1
    broken = World(raises={"load": ValueError("unreadable")})
    assert call(broken, "check", "tiny.kicad_sch").exit_code == 2
    assert call(World(), "check", "missing.kicad_sch").exit_code == 2
    assert call(World(cost=2.0), "check", "tiny.kicad_sch", "--max-cost", "1").exit_code == 2


def test_json_output_is_only_json(call):
    result = call(World(check_fix=connect()), "check", "tiny.kicad_sch", "--json", "--yes")
    run = json.loads(result.stdout)
    assert (run["status"], run["needs_repairs"], result.exit_code) == ("passed", True, 1)


def test_repairs_need_consent(call):
    result = call(World(check_fix=connect()), "check", "tiny.kicad_sch")
    assert result.exit_code == 1
    assert "use --yes" in result.output


def test_prompted_approval(call, monkeypatch):
    async def yes():
        return "y\n"

    monkeypatch.setattr(cli, "interactive", lambda: True)
    monkeypatch.setattr(cli, "read_line", yes)
    result = call(World(check_fix=connect()), "check", "tiny.kicad_sch")
    assert result.exit_code == 1
    assert "passes only with the repairs" in result.output
    assert "Connect U1 pin 3 to net VCC" in result.output


def test_runs_report_and_resume(call):
    world = World(design=design(en="VCC"), raises={"review": RuntimeError("down\x1b[31m")})
    first = call(world, "check", "tiny.kicad_sch")
    assert first.exit_code == 2
    assert "\x1b" not in first.output
    run_id = call(world, "runs").output.split()[0]
    assert "not a pass" in call(world, "report", run_id).output
    world.raises = {}
    resumed = call(world, "resume", run_id)
    assert resumed.exit_code == 0
    assert "reused" in resumed.output
    assert call(world, "report", "nope").exit_code == 2


def test_design_outside_the_workspace(call, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "x.kicad_sch"
    outside.write_text("x")
    assert call(World(design=design(en="VCC")), "check", outside).exit_code == 0
    assert list(outside.parent.iterdir()) == [outside]


def test_missing_datasheets_are_in_the_summary(call):
    result = call(World(design=design(en="VCC")), "check", "tiny.kicad_sch")
    assert "Not checked against a datasheet:\n  U1: no datasheet facts <b>" in result.output
