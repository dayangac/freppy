import json
import subprocess
import uuid

import pytest

from bench import guard

REAL_LIST = guard.LIST
PLAIN = "(kicad_pcb (old format without ids))" * 60
MARKS = [str(uuid.UUID(int=n, version=4)) for n in range(1, 41)]


@pytest.fixture(autouse=True)
def listed(tmp_path, monkeypatch):
    sketch = sorted(guard._hash(m) for m in MARKS[:20])[: guard._SKETCH]
    data = {"repos": [guard._hash(n) for n in guard._names("https://github.com/Own/Secret-Board")]}
    path = tmp_path / "guard.json"
    blob = guard._hash(guard._blob(PLAIN.encode()))
    path.write_text(json.dumps(data | {"files": [sketch], "blobs": [blob]}))
    monkeypatch.setattr(guard, "LIST", path)


def board(folder, marks):
    folder.mkdir()
    text = "".join(f'(symbol (uuid "{m}"))' for m in marks)
    (folder / "x.kicad_sch").write_text(f"(kicad_sch {text})")
    return str(folder)


@pytest.mark.parametrize(
    "target",
    [
        "https://github.com/own/secret-board",
        "https://github.com/Own/Secret-Board.git",
        "git@github.com:own/secret-board.git",
        "own/secret-board",
        "https://github.com/own/secret-board/tree/main/hw",
        "https://github.com/someone-else/secret-board",
    ],
)
def test_a_listed_repository_and_its_forks_are_forbidden(target):
    assert guard.forbidden(target)


def test_other_repositories_are_allowed():
    assert not guard.forbidden("own/other-board")


def test_a_renamed_copy_is_recognised_by_its_content(tmp_path):
    assert guard.forbidden(board(tmp_path / "copy", MARKS[:19]))
    assert not guard.forbidden(board(tmp_path / "mine", MARKS[20:]))


def test_a_clone_is_recognised_by_its_remote(tmp_path):
    folder = board(tmp_path / "clone", MARKS[20:])
    subprocess.run(["git", "init", "-q", folder], check=True)
    remote = ["remote", "add", "origin", "https://github.com/own/secret-board"]
    subprocess.run(["git", "-C", folder, *remote], check=True)
    assert guard.forbidden(folder)


def test_an_exact_copy_without_ids_is_recognised(tmp_path):
    (tmp_path / "copy.kicad_pcb").write_text(PLAIN)
    (tmp_path / "other.kicad_pcb").write_text(PLAIN + " ")
    assert guard.forbidden(str(tmp_path / "copy.kicad_pcb"))
    assert not guard.forbidden(str(tmp_path / "other.kicad_pcb"))


def test_the_blob_id_is_the_one_git_gives(tmp_path):
    (tmp_path / "f").write_text(PLAIN)
    out = subprocess.check_output(["git", "hash-object", tmp_path / "f"], text=True)
    assert guard._blob(PLAIN.encode()) == out.strip()


def test_output_is_one_word(tmp_path, monkeypatch, capsys):
    (tmp_path / "empty").mkdir()
    for target, word, code in (
        ("own/other-board", "allowed", 0),
        ("own/secret-board", "forbidden", 1),
        (str(tmp_path / "empty"), "forbidden", 1),
        ("just-a-word", "forbidden", 1),
    ):
        monkeypatch.setattr("sys.argv", ["guard", target])
        assert guard.main() == code
        assert capsys.readouterr().out == f"{word}\n"


def test_the_private_folder_and_secret_lists_are_forbidden(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "CORPUS", tmp_path)
    monkeypatch.setattr(guard, "PRIVATE", tmp_path / "private")
    (tmp_path / "heldout.json").write_text("{}")
    clone = tmp_path / "private" / "repos" / "a"
    clone.mkdir(parents=True)
    for target in (tmp_path, tmp_path / "private", clone, tmp_path / "heldout.json"):
        assert guard.forbidden(str(target))


def test_a_project_with_the_design_of_a_secret_case_is_listed_without_its_name(
    tmp_path, monkeypatch, capsys
):
    twin = {"repo": "https://github.com/other/Twin-Board", "commit": "", "design": ""}
    monkeypatch.setattr(guard, "TWINS", tmp_path / "twins.json")
    guard.TWINS.write_text(json.dumps([twin]))
    monkeypatch.setattr("bench.cases.load_cases", list)
    monkeypatch.setattr(guard, "CORPUS", tmp_path)
    (tmp_path / "placement.json").write_text('{"test": []}')
    monkeypatch.setattr("sys.argv", ["guard", "--update"])
    assert guard.main() == 0
    assert "twin" not in guard.LIST.read_text().lower()
    assert guard.forbidden("other/twin-board")
    assert not guard.forbidden("other/another-board")


def test_an_update_fails_when_the_private_list_is_missing(tmp_path, monkeypatch):
    before = guard.LIST.read_text()
    monkeypatch.setattr(guard, "TWINS", tmp_path / "missing.json")
    monkeypatch.setattr("bench.cases.load_cases", list)
    monkeypatch.setattr("sys.argv", ["guard", "--update"])
    with pytest.raises(FileNotFoundError):
        guard.main()
    assert guard.LIST.read_text() == before


@pytest.mark.skipif(not guard.TWINS.exists(), reason="the private list is on one machine only")
def test_every_project_on_the_private_list_is_forbidden(monkeypatch):
    monkeypatch.setattr(guard, "LIST", REAL_LIST)
    twins = json.loads(guard.TWINS.read_text())
    assert twins
    # Counted, so that a failure prints no name.
    assert sum(not guard.forbidden(t["repo"]) for t in twins) == 0
    text = REAL_LIST.read_text().lower()
    assert sum(t["repo"].split("/")[-1].lower() in text for t in twins) == 0
