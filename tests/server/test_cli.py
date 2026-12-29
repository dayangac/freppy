import json

import pytest
from engine_helpers import World, claim, connect, design, floating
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


def test_headline_counts_the_unchecked_parts_and_offers_a_deep_check(call):
    world = World(design=design(en="VCC"))
    world.gather_facts = no_facts
    modules = world.modules()
    why = "U1: no datasheet facts (not read, because the budget of this step was used up)."
    modules._overrides["facts_notes"] = lambda d, facts, cache: [why] if d.part("U1") else []
    world.modules = lambda: modules
    result = call(world, "check", "tiny.kicad_sch")
    assert result.exit_code == 0
    title = "PASSED (standard check), BUT 1 PART WAS NOT CHECKED AGAINST A DATASHEET\n"
    assert f"\n{title}0 errors and 0 warnings unresolved\n" in result.output
    run_id = result.output.split()[-1]
    assert f"freppy resume {run_id} --deep\n" in result.output


def test_a_deep_check_can_be_asked_for_at_once_or_later(call):
    world = World(design=design(en="VCC"))
    result = call(world, "check", "tiny.kicad_sch", "--deep")
    assert "\nPASSED (deep check), BUT 1 PART WAS NOT CHECKED" in result.output
    assert "--deep" not in result.output
    run_id = call(world, "check", "tiny.kicad_sch").output.split()[-1]
    before = world.worker.calls.count("review")
    assert "\nPASSED (deep check)" in call(world, "resume", run_id, "--deep").output
    assert world.worker.calls.count("review") == before
    # Without the option a deep run stays deep.
    assert "\nPASSED (deep check)" in call(world, "resume", run_id).output


def test_errors_and_warnings_are_listed_and_counted_as_distinct_faults(call):
    twin = claim("m1").model_copy(
        update={"rule": "review.en-floating", "locations": floating().locations}
    )
    minor = claim("m2", severity="warning", title="R1 runs hot")
    world = World(claims=[twin, minor])
    out = call(world, "check", "tiny.kicad_sch", "--no-repair").output.split("\nFINDINGS REMAIN")[1]
    assert "\n1 error and 1 warning unresolved\n  ERROR " in out
    assert out.count("  ERROR ") == out.count("  WARNING ") == 1


async def no_facts(d, worker, cache):
    return {}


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
    assert "NOT A PASS" in call(world, "report", run_id).output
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
