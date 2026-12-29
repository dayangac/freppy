from freppy.engine import Engine
from freppy.engine.modules import Modules
from freppy.parts import load_part, use_project

PART = """(footprint "MINE" (layer "F.Cu") (attr smd)
(pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask")))"""


def test_builds_find_the_parts_that_the_workspace_keeps(tmp_path):
    folder = tmp_path / ".freppy" / "parts" / "project.pretty"
    folder.mkdir(parents=True)
    (folder / "MINE.kicad_mod").write_text(PART)
    try:
        Engine(tmp_path, Modules())
        assert len(load_part("project:MINE").pads) == 2
    finally:
        use_project(None)
