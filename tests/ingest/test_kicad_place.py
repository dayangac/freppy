from pathlib import Path

import pytest

from freppy.author.symbols import symbol_dirs
from freppy.export import fill
from freppy.ingest.kicad_cli import app_folder
from freppy.parts.kicad import library_dirs

pytestmark = pytest.mark.skipif("sys.platform != 'darwin'", reason="only the Mac app is one folder")


@pytest.fixture
def other_kicad(tmp_path, monkeypatch) -> Path:
    """A second KiCad beside the installed one, chosen with KICAD_CLI."""
    contents = tmp_path / "Other KiCad.app/Contents"
    python = contents / "Frameworks/Python.framework/Versions/Current/bin/python3"
    for file in (contents / "MacOS/kicad-cli", python):
        file.parent.mkdir(parents=True)
        file.write_text("")
    for name in ("symbols", "footprints"):
        (contents / "SharedSupport" / name).mkdir(parents=True)
    monkeypatch.setenv("KICAD_CLI", str(contents / "MacOS/kicad-cli"))
    return contents


def test_everything_comes_from_the_kicad_that_was_chosen(other_kicad):
    assert app_folder() == other_kicad
    assert fill._python().startswith(str(other_kicad))
    installed = "/Applications/KiCad"
    for found, name in ((symbol_dirs(), "symbols"), (library_dirs(), "footprints")):
        assert other_kicad / "SharedSupport" / name in found
        assert not [p for p in found if str(p).startswith(installed)]


def test_without_a_choice_the_installed_app_is_used(monkeypatch):
    monkeypatch.delenv("KICAD_CLI", raising=False)
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    assert app_folder() == Path("/Applications/KiCad/KiCad.app/Contents")


def test_a_wrapper_outside_an_app_falls_back_to_the_installed_app(tmp_path, monkeypatch):
    wrapper = tmp_path / "kicad-cli"
    wrapper.write_text("")
    monkeypatch.setenv("KICAD_CLI", str(wrapper))
    assert app_folder() == Path("/Applications/KiCad/KiCad.app/Contents")


def test_a_kicad_that_was_never_opened_gets_the_library_tables_it_ships(other_kicad, tmp_path, monkeypatch):
    from freppy.ingest.kicad_cli import _copy_config

    template = other_kicad / "SharedSupport/template"
    template.mkdir()
    for name in ("sym-lib-table", "fp-lib-table"):
        (template / name).write_text(f"shipped {name}")
    own = tmp_path / "settings"
    (own / "11.0").mkdir(parents=True)
    (own / "11.0/fp-lib-table").write_text("the user's own")
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(own))
    _copy_config("11.0", tmp_path / "copy")
    assert (tmp_path / "copy/sym-lib-table").read_text() == "shipped sym-lib-table"
    assert (tmp_path / "copy/fp-lib-table").read_text() == "the user's own"
    assert not (own / "11.0/sym-lib-table").exists()
