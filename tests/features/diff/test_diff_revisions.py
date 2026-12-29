import subprocess

import pytest

from freppy.features.diff.revisions import GitError, commits, extract


def git(folder, *args, data=None):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-C", str(folder), *args],
        check=True, capture_output=True, input=data,
    ).stdout.decode().strip()  # fmt: skip


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    hw = root / "hw"
    (hw / "sheets").mkdir(parents=True)
    git(root, "init", "-q")
    (root / "shared.kicad_sch").write_text("(kicad_sch shared)")
    (hw / "b.kicad_pcb").write_text("(kicad_pcb old)")
    (hw / "b.kicad_pro").write_text("{}")
    (hw / "b.kicad_sch").write_text('(kicad_sch (property "Sheetfile" "../shared.kicad_sch"))')
    (hw / "notes.txt").write_text("not a design file")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    (hw / "b.kicad_pcb").write_text("(kicad_pcb new)")
    git(root, "commit", "-qam", "second")
    (hw / "b.kicad_pcb").write_text("(kicad_pcb unsaved)")
    return root


def test_an_old_version_comes_out_without_a_checkout(repo, tmp_path):
    out = tmp_path / "out"
    path = extract(repo / "hw" / "b.kicad_pcb", "HEAD~1", out)
    assert path.read_text() == "(kicad_pcb old)"
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert names == {"hw/b.kicad_pcb", "hw/b.kicad_pro", "hw/b.kicad_sch", "shared.kicad_sch"}
    assert (repo / "hw" / "b.kicad_pcb").read_text() == "(kicad_pcb unsaved)"


def test_the_commits_of_a_design(repo):
    assert [c.subject for c in commits(repo / "hw" / "b.kicad_pro")] == ["second", "first"]


@pytest.mark.parametrize("name", ["--output=x", "-h", "HEAD:hw", "a b", "", "nowhere", "$(id)"])
def test_bad_revisions(repo, tmp_path, name):
    with pytest.raises(GitError):
        extract(repo / "hw" / "b.kicad_pcb", name, tmp_path / "out")


def test_programs_named_by_the_repository_do_not_run(repo, tmp_path):
    mark = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch '{mark}'\ncat\n")
    script.chmod(0o755)
    (repo / ".gitattributes").write_text("*.kicad_pcb diff=evil filter=evil\n")
    for key in ("diff.evil.textconv", "diff.evil.command", "filter.evil.smudge",
                "core.fsmonitor", "core.pager", "pager.show", "gpg.program"):  # fmt: skip
        git(repo, "config", key, str(script))
    git(repo, "config", "log.showSignature", "true")
    mark.unlink(missing_ok=True)
    extract(repo / "hw" / "b.kicad_pcb", "HEAD", tmp_path / "out")
    commits(repo / "hw" / "b.kicad_pcb")
    assert not mark.exists()


def test_a_name_in_the_tree_cannot_leave_the_folder(repo, tmp_path):
    blob = git(repo, "hash-object", "-w", "--stdin", data=b"(kicad_sch x)")
    raw = b"100644 ..\0" + bytes.fromhex(blob)
    bad = git(repo, "hash-object", "-t", "tree", "-w", "--stdin", "--literally", data=raw)
    files = git(repo, "ls-tree", "HEAD:hw")
    tree = git(repo, "mktree", data=files.encode() + b"\n")
    # `mktree` refuses such names, so the outer tree is written by hand too.
    outer = b"40000 hw\0" + bytes.fromhex(tree) + b"40000 up\0" + bytes.fromhex(bad)
    top = git(repo, "hash-object", "-t", "tree", "-w", "--stdin", "--literally", data=outer)
    commit = git(repo, "commit-tree", top, "-m", "bad")
    out = tmp_path / "deep" / "out"
    extract(repo / "hw" / "b.kicad_pcb", commit, out)
    assert [p.name for p in tmp_path.glob("deep/*")] == ["out"]


def test_lfs_pointers_and_missing_files_are_named(repo, tmp_path):
    (repo / "hw" / "b.kicad_pcb").write_text("version https://git-lfs.github.com/spec/v1\noid x\n")
    git(repo, "commit", "-qam", "lfs")
    with pytest.raises(GitError, match="LFS"):
        extract(repo / "hw" / "b.kicad_pcb", "HEAD", tmp_path / "a")
    with pytest.raises(GitError, match="does not exist"):
        extract(repo / "hw" / "c.kicad_pcb", "HEAD", tmp_path / "b")


def test_outside_a_repository(tmp_path):
    with pytest.raises(GitError, match="not in a git repository"):
        commits(tmp_path / "x.kicad_pcb")
