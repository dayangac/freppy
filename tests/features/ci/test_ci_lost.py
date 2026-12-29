import json
import shutil

import pytest
from ci_tools import git
from test_ci import PCB, ci, engine  # noqa: F401

from freppy.engine import Engine
from freppy.features.ci.lost import find_lost

PRO = json.dumps({"board": {"design_settings": {"rules": {}}}})
pytestmark = pytest.mark.usefixtures("engine")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for name in "ab":
        folder = root / "hw" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.kicad_pcb").write_text(PCB.format(x=5 + ord(name) % 2))
        (folder / f"{name}.kicad_pro").write_text(PRO)
    git(root, "init", "-q")
    commit(root)
    return root


def commit(root):
    git(root, "add", "-A")
    git(root, "commit", "-qm", "x")


def outside(repo):
    other = repo.parent / "outside"
    other.mkdir()
    (other / "a.kicad_pcb").write_text(PCB.format(x=9))
    (other / "a.kicad_pro").write_text(PRO)
    return other


def compared(repo, *more):
    commit(repo)
    return ci(repo / "hw", "--base", "HEAD~1", *more)


def check_hidden(done, name):
    assert done.exit_code == 2, done.output
    assert "Passed" not in done.output
    assert name in done.output


def test_a_design_that_became_a_link_is_not_checked(repo):
    shutil.rmtree(repo / "hw/a")
    (repo / "hw/a").mkdir()
    (repo / "hw/a/a.kicad_pcb").symlink_to(outside(repo) / "a.kicad_pcb")
    done = compared(repo, "--junit", str(repo / "out.xml"))
    check_hidden(done, "hw/a/a.kicad_pro: ")
    assert "a.kicad_pcb is now a link" in done.output
    assert 'errors="1"' in (repo / "out.xml").read_text()


def test_a_folder_that_became_a_link(repo):
    shutil.rmtree(repo / "hw/a")
    (repo / "hw/a").symlink_to(outside(repo))
    check_hidden(compared(repo), "hw/a is now a link")


def test_a_link_to_another_design_of_the_repository(repo):
    shutil.rmtree(repo / "hw/a")
    (repo / "hw/a").symlink_to(repo / "hw/b")
    check_hidden(compared(repo), "hw/a is now a link")


def test_the_named_folder_that_became_a_link(repo):
    shutil.move(repo / "hw", repo.parent / "away")
    (repo / "hw").symlink_to(repo.parent / "away")
    check_hidden(compared(repo), "hw is now a link")


def test_only_the_board_of_a_design_became_a_link(repo):
    (repo / "hw/a/a.kicad_pcb").unlink()
    (repo / "hw/a/a.kicad_pcb").symlink_to(outside(repo) / "a.kicad_pcb")
    check_hidden(compared(repo), "a.kicad_pcb is now a link")


def test_a_new_design_whose_board_is_a_link_out(repo):
    (repo / "hw/n").mkdir()
    (repo / "hw/n/n.kicad_pro").write_text(PRO)
    (repo / "hw/n/n.kicad_pcb").symlink_to(outside(repo) / "a.kicad_pcb")
    done = compared(repo)
    check_hidden(done, "n.kicad_pcb is a link that leads out of the repository")
    assert "far" not in done.output


@pytest.mark.parametrize("place", ["hw/backup/a", "hw/.a", "attic/a", "hw/a-backups"])
def test_a_design_that_moved_out_of_sight(repo, place):
    (repo / place).parent.mkdir(exist_ok=True)
    (repo / "hw/a").rename(repo / place)
    (repo / place / "a.kicad_pcb").write_text(PCB.format(x=9))
    done = compared(repo)
    check_hidden(done, "hw/a/a.kicad_pro: ")
    assert f"{place}/a.kicad_p" in done.output


def test_a_design_that_moved_out_of_sight_under_a_new_name(repo):
    (repo / "hw/backup").mkdir()
    (repo / "hw/a/a.kicad_pcb").rename(repo / "hw/backup/z.kicad_pcb")
    shutil.rmtree(repo / "hw/a")
    check_hidden(compared(repo), "hw/backup/z.kicad_pcb")


def test_only_the_board_moved_out_of_sight(repo):
    (repo / "hw/backup").mkdir()
    (repo / "hw/a/a.kicad_pcb").rename(repo / "hw/backup/a.kicad_pcb")
    check_hidden(compared(repo), "hw/backup/a.kicad_pcb")


def test_a_deleted_design_is_named_and_passes(repo):
    shutil.rmtree(repo / "hw/a")
    done = compared(repo, "--markdown", str(repo / "m.md"), "--json", str(repo / "j.json"))
    assert done.exit_code == 0, done.output
    assert "hw/a/a.kicad_pro was deleted or renamed after HEAD~1" in done.output
    assert "Passed: 1 design; gone since the base: 1" in done.output
    assert "gone since the base: 1" in (repo / "m.md").read_text()
    assert json.loads((repo / "j.json").read_text())["deleted"] == ["hw/a/a.kicad_pro"]


def test_a_deleted_board_of_a_design_is_named(repo):
    board, sheet = repo / "hw/a/a.kicad_pcb", repo / "hw/a/a.kicad_sch"
    sheet.write_text("(kicad_sch (version 20250114))")
    commit(repo)
    board.unlink()
    commit(repo)
    now = [board.with_suffix(".kicad_pro"), repo / "hw/b/b.kicad_pro"]
    found = find_lost(Engine(repo), repo, [repo / "hw"], now, "HEAD~1")
    assert "hw/a/a.kicad_pcb" in found.deleted
    assert found.hidden == {}


def test_the_last_design_is_deleted(repo):
    shutil.rmtree(repo / "hw/a")
    shutil.rmtree(repo / "hw/b")
    (repo / "hw/readme").write_text("x")
    done = compared(repo)
    assert done.exit_code == 2
    assert "hw/b/b.kicad_pro was deleted" in done.output


def test_a_renamed_design_is_checked_as_a_new_one(repo):
    (repo / "hw/a").rename(repo / "hw/c")
    done = compared(repo)
    assert done.exit_code == 1, done.output
    assert "hw/a/a.kicad_pro was deleted or renamed" in done.output


def test_two_repositories_in_one_call(repo, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    shutil.rmtree(other / "hw/b")
    for root in (repo, other):
        (root / "note").write_text("x")
        commit(root)
    done = ci(repo / "hw", other / "hw", "--base", "HEAD~1")
    assert done.exit_code == 0, done.output
    assert "hw/b/b.kicad_pro was deleted" in done.output


def test_a_file_that_stops_being_a_design_of_its_own(repo):
    folder = repo / "hw/s"
    folder.mkdir()
    (folder / "s.kicad_sch").write_text("(kicad_sch (version 20250114))")
    commit(repo)
    (folder / "x.kicad_pro").write_text(PRO)
    check_hidden(compared(repo), "hw/s/s.kicad_sch: ")


def test_a_project_file_that_appears_beside_a_board_can_loosen_nothing(repo):
    folder = repo / "hw/p"
    folder.mkdir()
    (folder / "p.kicad_pcb").write_text(PCB.format(x=7))
    commit(repo)
    ignored = {"board": {"design_settings": {"rule_severities": {"clearance": "ignore"}}}}
    (folder / "p.kicad_pro").write_text(json.dumps(ignored))
    done = compared(repo)
    assert done.exit_code == 1, done.output
    assert "Severity clearance: error, now ignore" in done.output
    assert "new design" not in done.output


def test_a_backup_that_was_always_there_is_no_reason_to_stop(repo):
    (repo / "hw/backup").mkdir()
    (repo / "hw/backup/old.kicad_pcb").write_text(PCB.format(x=1))
    commit(repo)
    (repo / "hw/b/note.txt").write_text("x")
    done = compared(repo)
    assert (done.exit_code, "Passed: 2 designs\n" in done.output) == (0, True), done.output
