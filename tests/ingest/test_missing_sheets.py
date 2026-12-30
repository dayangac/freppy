import shutil

import pytest

from freppy.ingest import load, native_checks
from freppy.ingest.kicad_files import unread_sheets


@pytest.fixture
def copy(tiny, tmp_path):
    shutil.copytree(tiny, tmp_path / "tiny")
    return tmp_path / "tiny"


def gaps(folder):
    return [f for f in native_checks(folder) if f.rule == "erc_not_run"]


def test_a_complete_project_has_no_gap(copy):
    assert unread_sheets(copy / "tiny.kicad_sch") == []
    assert gaps(copy) == []
    assert not [w for w in load(copy).warnings if "sheet" in w]


def test_a_missing_sheet_is_not_a_pass(copy):
    (copy / "sub/load.kicad_sch").unlink()
    [gap] = gaps(copy)
    assert "sub/load.kicad_sch" in gap.detail and "tiny.kicad_sch" in gap.detail
    assert any("sub/load.kicad_sch" in w for w in load(copy).warnings)


def test_a_file_that_is_no_schematic_is_named_too(copy):
    (copy / "sub/load.kicad_sch").write_text("version https://git-lfs.github.com/spec/v1")
    [gap] = gaps(copy)
    assert "sub/load.kicad_sch" in gap.detail


def test_a_link_that_leaves_the_project_is_not_read(copy, tmp_path):
    sheet = copy / "sub/load.kicad_sch"
    sheet.rename(tmp_path / "elsewhere.kicad_sch")
    sheet.symlink_to(tmp_path / "elsewhere.kicad_sch")
    assert unread_sheets(copy / "tiny.kicad_sch") == [("sub/load.kicad_sch", "tiny.kicad_sch")]


def test_the_sheet_of_a_sheet_and_each_name_once(tmp_path):
    def sheet(*names):
        return "(kicad_sch" + "".join(f' (sheet (property "Sheetfile" "{n}"))' for n in names) + ")"

    (tmp_path / "a.kicad_sch").write_text(sheet("b.kicad_sch", "b.kicad_sch", "a.kicad_sch"))
    (tmp_path / "b.kicad_sch").write_text(sheet("c.kicad_sch", "c.kicad_sch", "old.sch"))
    assert unread_sheets(tmp_path / "a.kicad_sch") == [
        ("c.kicad_sch", "b.kicad_sch"), ("old.sch", "b.kicad_sch"),
    ]  # fmt: skip
