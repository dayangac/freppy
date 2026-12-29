from __future__ import annotations

import pytest

from freppy.parts import PartError, load_part, search_parts, use_project
from freppy.parts.kicad import project_folder

TEXT = """(footprint "zz_own_part" (layer "F.Cu") (descr "a zzgizmo of my own")
  (property "MPN" "ZZ-1" (at 0 0) (layer "F.Fab"))
  (property "Status" "read from a datasheet, not confirmed" (at 0 0) (layer "F.Fab"))
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste") (pinfunction "VCC"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste")))"""


@pytest.fixture
def workspace(tmp_path):
    folder = project_folder(tmp_path)
    folder.mkdir(parents=True)
    use_project(tmp_path)
    yield folder
    use_project(None)


def test_a_saved_part_is_found_at_once(workspace):
    assert not any(h.kind == "project" for h in search_parts("zzgizmo"))
    (workspace / "zz_own_part.kicad_mod").write_text(TEXT)
    hit = search_parts("zzgizmo")[0]
    assert (hit.source, hit.kind) == ("project:zz_own_part", "project")
    part = load_part(hit.source)
    assert part.pin_names == {"1": "VCC"} and part.mpn == "ZZ-1"
    assert "read from a datasheet, not confirmed" in part.warnings


def test_links_and_paths_do_not_leave_the_folder(workspace, tmp_path):
    (tmp_path / "secret.kicad_mod").write_text(TEXT)
    (workspace / "link.kicad_mod").symlink_to(tmp_path / "secret.kicad_mod")
    for name in ("project:link", "project:../secret", "project:nothing"):
        with pytest.raises(PartError):
            load_part(name)


def test_an_installed_library_of_the_same_name_comes_first(workspace, tmp_path, monkeypatch):
    installed = tmp_path / "installed" / "project.pretty"
    installed.mkdir(parents=True)
    (installed / "zz_own_part.kicad_mod").write_text(TEXT.replace("ZZ-1", "INSTALLED"))
    (workspace / "zz_own_part.kicad_mod").write_text(TEXT)
    monkeypatch.setenv("FREPPY_FOOTPRINTS", str(tmp_path / "installed"))
    assert load_part("project:zz_own_part").mpn == "INSTALLED"
