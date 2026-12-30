import json
import shutil
from pathlib import Path
from xml.etree import ElementTree

import pytest
from ci_tools import git, python, xmllint
from typer.testing import CliRunner

from freppy import cli
from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.features.ci import output
from freppy.features.ci.model import Checked, Item, Report
from freppy.features.diff import kept
from freppy.models import Finding, Location

SCHEMAS = Path(__file__).parent / "schemas"
PCB = """(kicad_pcb (version 20250901) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
 (footprint "R" (layer "F.Cu") (at {x} 5)
  (property "Reference" "R1")
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "A")))
 (gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts")))"""


def finding(name, severity="error", title=None):
    return Finding(
        id=name, rule=f"drc_{name}", severity=severity, title=title or name, detail="why",
        origin="native", locations=[Location(ref="R1", pin="1")],
    )  # fmt: skip


@pytest.fixture
def engine(monkeypatch):
    """Finds `always`, and `far` or `close` by the place of R1."""

    def native(path):
        text = path.read_text()
        extra = [("far", "(at 9 5)"), ("close", "(at 5 5)")]
        return [finding("always"), *(finding(n) for n, at in extra if at in text)]

    made = Modules(native_checks=native, run_checks=lambda design, facts: [])
    monkeypatch.setattr(cli, "make_engine", lambda root: Engine(root, made))
    kept._kept.clear()
    yield made
    kept._kept.clear()


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "hw").mkdir()
    (tmp_path / "hw/b.kicad_pcb").write_text(PCB.format(x=5))
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "first")
    return tmp_path


def ci(*args):
    return CliRunner().invoke(cli.app, ["ci", *map(str, args)])


def move(repo, x):
    (repo / "hw/b.kicad_pcb").write_text(PCB.format(x=x))


def test_only_findings_newer_than_the_base_fail(engine, repo):
    assert ci(repo).exit_code == 1
    assert ci(repo, "--base", "HEAD").exit_code == 0
    move(repo, 9)
    done = ci(repo, "--base", "HEAD")
    assert done.exit_code == 1, done.output
    assert "hw/b.kicad_pcb: 1 new, 1 known, 1 gone, 0 accepted" in done.output
    assert "FAIL error far (R1.1) [far] hw/b.kicad_pcb:3" in done.output


def test_an_accepted_finding_passes_with_its_reason(engine, repo):
    assert ci(repo, "--accept", "always").exit_code == 2
    assert not (repo / "freppy-baseline.json").exists()
    assert ci(repo, "--accept", "nothing", "--reason", "x").exit_code == 2
    done = ci(repo, "--accept", "always", "--reason", "by design")
    assert done.exit_code == 1
    assert ci(repo, "--accept", "close", "--reason", "tight").exit_code == 0
    done = ci(repo, "--json", "-")
    assert done.exit_code == 0
    items = json.loads(done.stdout)["designs"][0]["items"]
    assert [(i["state"], i["reason"]) for i in items] == [
        ("accepted", "by design"), ("accepted", "tight"),
    ]  # fmt: skip
    move(repo, 7)
    assert "no longer needed in the baseline: close" in ci(repo).output


def test_a_pull_request_cannot_accept_its_own_findings(engine, repo):
    move(repo, 9)
    assert ci(repo, "--accept", "all", "--reason", "x").exit_code == 0
    done = ci(repo, "--base", "HEAD")
    assert done.exit_code == 1
    assert "freppy-baseline.json differs from HEAD" in done.output
    assert ci(repo, "--base", "HEAD", "--own-baseline").exit_code == 0


@pytest.mark.parametrize(
    "content", ["{", "[]", '{"version": 2}', '{"accepted": [{"id": "always"}]}']
)
def test_a_broken_baseline_is_an_error(engine, repo, content):
    (repo / "freppy-baseline.json").write_text(content)
    done = ci(repo)
    assert done.exit_code == 2
    assert "freppy-baseline.json is not a baseline" in done.output


def test_a_check_that_did_not_run_does_not_pass(engine, repo):
    def missing(path):
        raise FileNotFoundError("kicad-cli was not found")

    object.__setattr__(engine, "native_checks", missing)
    done = ci(repo)
    assert done.exit_code == 2, done.output
    assert "not checked" in done.output


def test_a_sheet_that_was_not_read_does_not_pass(engine, repo):
    gap = Finding(
        id="g", rule="erc_not_run", severity="warning", title="The sheet b.kicad_sch was not read",
        detail="gone", origin="native",
    )  # fmt: skip
    object.__setattr__(engine, "native_checks", lambda path: [gap])
    done = ci(repo)
    assert done.exit_code == 2, done.output
    assert "not checked: The sheet b.kicad_sch was not read" in done.output


def test_wrong_calls_are_not_a_pass(engine, repo, tmp_path_factory):
    assert ci(repo / "nowhere").exit_code == 2
    assert ci(tmp_path_factory.mktemp("empty")).exit_code == 2
    assert ci(repo, "--base", "nowhere").exit_code == 2
    assert ci(repo, "--base", "--output=x").exit_code == 2


def test_a_design_that_is_new_has_only_new_findings(engine, repo):
    (repo / "hw/c.kicad_pcb").write_text(PCB.format(x=5))
    done = ci(repo, "--base", "HEAD")
    assert done.exit_code == 1
    assert "it does not exist at HEAD" in done.output


def test_a_link_to_a_design_outside_is_left_out(engine, repo, tmp_path_factory):
    other = tmp_path_factory.mktemp("other") / "secret.kicad_pcb"
    other.write_text(PCB.format(x=5))
    (repo / "hw/secret.kicad_pcb").symlink_to(other)
    assert "secret" not in ci(repo).output


def test_a_pull_request_that_loosens_a_rule_fails_until_the_base_accepts_it(engine, repo):
    project = repo / "hw/b.kicad_pro"

    def write(**settings):
        project.write_text(json.dumps({"board": {"design_settings": settings}}))

    write(rules={"min_hole_to_hole": 0.3})
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "project")
    assert ci(repo, "--base", "HEAD").exit_code == 0
    write(rules={"min_hole_to_hole": 0.4})
    assert ci(repo, "--base", "HEAD").exit_code == 0
    hidden = "clearance|1|2|a|b"
    for loose in (
        {"rules": {"min_hole_to_hole": 0.2}},
        {"rules": {"min_hole_to_hole": 0.3}, "rule_severities": {"clearance": "ignore"}},
        {"rules": {"min_hole_to_hole": 0.3}, "drc_exclusions": [hidden]},
    ):
        write(**loose)
        done = ci(repo, "--base", "HEAD")
        assert done.exit_code == 1, done.output
        assert "hw/b.kicad_pro:1" in done.output
    base = project.read_text()
    assert ci(repo, "--base", "HEAD", "--accept", "all", "--reason", "checked").exit_code == 0
    assert ci(repo, "--base", "HEAD").exit_code == 1
    git(repo, "add", "freppy-baseline.json")
    git(repo, "commit", "-qm", "accept")
    assert project.read_text() == base
    assert ci(repo, "--base", "HEAD").exit_code == 0
    write(rules={"min_hole_to_hole": 0.3}, drc_exclusions=[hidden, "clearance|3|4|c|d"])
    assert ci(repo, "--base", "HEAD").exit_code == 1


NASTY = "::error::x ##[add-path]y | `a` @team <img src=x> [l](http://e.example) \x1b[31m\x00\ufffe\u202e]]> \u200b"


@pytest.fixture
def report():
    items = [
        Item(finding=finding("a", title=NASTY), file="h w/ü#1.kicad_sch", line=4),
        Item(finding=finding("b", "warning"), file="b.kicad_pcb"),
        Item(finding=finding("c"), state="known", file="b.kicad_pcb"),
        Item(finding=finding("d"), state="accepted", reason=NASTY, file="b.kicad_pcb"),
    ]
    designs = [
        Checked(design=NASTY, items=items, gone=[finding("g", title=NASTY)], changes=[NASTY]),
        Checked(design="clean.kicad_pro", seconds=1234.5678),
        Checked(design="broken.kicad_pro", problems=[NASTY]),
    ]
    return Report(version="0.1.0", base="main", designs=designs)


def test_text_of_a_design_cannot_give_orders(report):
    lines = output.text(report)
    assert not any(line.lstrip().startswith("::") or "##[" in line for line in lines)
    assert all(c.isprintable() for line in lines for c in line)
    page = output.markdown(report)
    for part in ("<img", "[l](", "@team", "http://", "`", "\x1b", "\u202e", "| `a"):
        assert part not in page


def test_a_long_summary_is_cut(report):
    report.designs *= 400
    page = output.markdown(report)
    assert len(page) <= 65536
    assert page.count("<details>") == page.count("</details>")


def test_junit_counts(report):
    suites = ElementTree.fromstring(output.junit(report)).findall("testsuite")
    seen = [tuple(int(s.get(k)) for k in ("tests", "failures", "errors")) for s in suites]
    assert seen == [(4, 1, 0), (1, 0, 0), (1, 0, 1)]
    assert [len(s.findall("testcase")) for s in suites] == [4, 1, 1]


@pytest.mark.skipif(not shutil.which("xmllint"), reason="needs xmllint")
@pytest.mark.parametrize("schema", ["junit-10.xsd", "JUnit.xsd"])
def test_junit_follows_the_schema(report, tmp_path, schema):
    path = tmp_path / "out.xml"
    path.write_text(output.junit(report), encoding="utf-8")
    done = xmllint(SCHEMAS / schema, path)
    assert done.returncode == 0, done.stderr


def test_sarif_follows_the_schema(report):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((SCHEMAS / "sarif-2.1.0.json").read_text())
    jsonschema.Draft7Validator(schema).validate(json.loads(output.sarif(report)))


def test_sarif_says_what_is_new_and_what_is_accepted(report):
    run = json.loads(output.sarif(report))["runs"][0]
    assert [r["baselineState"] for r in run["results"]].count("unchanged") == 1
    assert sum(bool(r["suppressions"]) for r in run["results"]) == 1
    place = run["results"][0]["locations"][0]["physicalLocation"]
    assert place["artifactLocation"]["uri"] == "h%20w/%C3%BC%231.kicad_sch"
    assert run["invocations"][0]["executionSuccessful"] is False


FORMS = {"--json": "r.json", "--junit": "r.xml", "--sarif": "r.sarif", "--markdown": "r.md"}


@pytest.mark.parametrize("option", FORMS)
def test_a_report_replaces_only_an_earlier_report(engine, repo, option):
    board = repo / "hw/b.kicad_pcb"
    notes = repo / FORMS[option]
    notes.write_text('{"name": "mine"}')
    for file in (board, notes):
        before = file.read_bytes()
        done = ci(repo, option, file)
        assert done.exit_code == 2, done.output
        assert "is not a report of freppy" in done.output
        assert file.read_bytes() == before
    notes.unlink()
    for _ in range(2):
        assert ci(repo, option, notes).exit_code == 1
    move(repo, 7)
    assert ci(repo, "--accept", "all", "--reason", "x", option, notes).exit_code == 0
    assert ci(repo, option, notes).exit_code == 0


def test_a_report_of_another_kind_is_kept(engine, repo):
    assert ci(repo, "--json", repo / "r").exit_code == 1
    assert ci(repo, "--sarif", repo / "r").exit_code == 2


def test_accepting_touches_no_file_beside_the_baseline(engine, repo):
    board = repo / "hw/b.kicad_pcb"
    before = board.read_bytes()
    mine = repo / "freppy-baseline.json.part"
    mine.symlink_to(board)
    assert ci(repo, "--accept", "all", "--reason", "x").exit_code == 0
    assert board.read_bytes() == before and mine.is_symlink()
    assert sorted(p.name for p in repo.glob("*.json*")) == ["freppy-baseline.json", mine.name]


@pytest.mark.parametrize("option", ["--json", "--junit", "--sarif", "--markdown"])
@pytest.mark.parametrize("there", [False, True])
def test_a_report_is_not_written_through_a_link(engine, repo, tmp_path_factory, option, there):
    target, link = tmp_path_factory.mktemp("other") / "x", repo / "rep"
    if there:
        target.touch()
    link.symlink_to(target)
    done = ci(repo, option, link)
    assert done.exit_code == 2, done.output
    assert "is a link" in done.output
    assert target.exists() is there
    assert not there or target.read_text() == ""


def test_a_link_to_an_earlier_report_and_a_device_are_allowed(engine, repo):
    ci(repo, "--json", repo / "old.json")
    before = (repo / "old.json").read_text()
    (repo / "rep").symlink_to(repo / "old.json")
    move(repo, 9)
    assert ci(repo, "--json", repo / "rep").exit_code == 1
    assert (repo / "old.json").read_text() != before
    assert ci(repo, "--json", "/dev/null").exit_code == 1


def test_a_report_goes_to_a_redirected_output(tmp_path):
    code = (
        "from pathlib import Path; from freppy.features.ci import output; "
        "assert output.may_replace(Path('/dev/stdout'), output.as_json)"
    )
    with (tmp_path / "out").open("w") as out:
        assert python(code, out).returncode == 0
