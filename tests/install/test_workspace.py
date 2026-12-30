import pytest
from typer.testing import CliRunner

from freppy import cli


@pytest.fixture
def served(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "make_engine", lambda folder: seen.append(folder))
    monkeypatch.setattr(cli, "serve", lambda *args, **kwargs: None)
    return seen


def test_a_new_workspace_is_made(served, tmp_path):
    result = CliRunner().invoke(cli.app, ["gui", str(tmp_path / "boards")])
    assert result.exit_code == 0
    assert (tmp_path / "boards").is_dir() and served == [tmp_path / "boards"]
    assert "New folder" in result.output


def test_only_the_last_folder_is_made(served, tmp_path):
    result = CliRunner().invoke(cli.app, ["gui", str(tmp_path / "typo" / "boards")])
    assert result.exit_code == 2 and not served
    assert not (tmp_path / "typo").exists()


def test_a_file_is_no_workspace(served, tmp_path):
    (tmp_path / "boards").write_text("")
    assert CliRunner().invoke(cli.app, ["gui", str(tmp_path / "boards")]).exit_code == 2
    assert not served
