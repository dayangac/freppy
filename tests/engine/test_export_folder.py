import pytest
from build_helpers import Author, candidate
from test_layout import FAB

from freppy.engine.drc import export


@pytest.mark.parametrize("bare", [True, False])
def test_a_folder_with_files_is_never_emptied(tmp_path, monkeypatch, bare):
    work = tmp_path / "project"
    (work / "sub").mkdir(parents=True)
    kept = [work / "notes.txt", work / "sub" / "board.kicad_pcb"]
    for file in kept:
        file.write_text("mine")
    monkeypatch.chdir(work)
    path = type(work)("x.kicad_pcb") if bare else work / "x.kicad_pcb"
    with pytest.raises(FileExistsError, match="holds files"):
        export(Author().modules(), candidate("c1").design, path, FAB)
    assert [file.read_text() for file in kept] == ["mine", "mine"]
    assert sorted(p.name for p in work.iterdir()) == ["notes.txt", "sub"]


@pytest.mark.parametrize("there", [True, False])
def test_an_empty_or_new_folder_is_used(tmp_path, there):
    folder = tmp_path / "out"
    if there:
        folder.mkdir()
    export(Author().modules(), candidate("c1").design, folder / "x.kicad_pcb", FAB)
    assert (folder / "x.kicad_pcb").is_file()
