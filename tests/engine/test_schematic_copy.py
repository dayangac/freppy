import shutil
from pathlib import Path

import pytest
from engine_helpers import World, connect, design

from freppy.engine import Modules
from freppy.engine.repair import RepairResult
from freppy.engine.report import _schematic
from freppy.engine.schematic import SchematicResult, patch_schematic
from freppy.export import ExportError, SchematicPatch
from freppy.ingest import IngestError, apply_edits, load
from freppy.models import EditOp, Finding

BOARD = Path(__file__).parent / "boards" / "enable_low"
STEP = "In the schematic, disconnect U1 pin 3 from GND and connect it to VIN"
kicad = pytest.mark.skipif(not Modules().kicad(), reason="needs KiCad")


@pytest.fixture
def designs(tmp_path):
    shutil.copytree(BOARD, tmp_path / "in")
    before = load(tmp_path / "in" / "enable_low.kicad_pro")
    return before, apply_edits(before, [EditOp(op="connect", ref="U1", pin="3", net="VIN")])


def told(design, result):
    return "\n".join(_schematic(RepairResult(design=design, schematic=result)))


@kicad
def test_the_repairs_go_into_a_copy_of_the_schematic(designs, tmp_path):
    result = patch_schematic(Modules(), *designs, tmp_path / "out")
    assert (result.reason, result.changed) == ("", ["enable_low.kicad_sch"])
    assert result.erc is not None
    made = load(tmp_path / "out" / "enable_low.kicad_sch")
    assert made.part("U1").pin("3").net == "VIN"
    text = told(designs[1], result)
    assert "in the folder `schematic` of this run. Changed: enable\\_low.kicad\\_sch" in text


@kicad
def test_steps_are_listed_when_the_schematic_cannot_be_patched(designs, tmp_path):
    def refuse(*args, **options):
        raise ExportError("U1 pin 3 is hidden in the schematic")

    result = patch_schematic(Modules(patch_kicad_sch=refuse), *designs, tmp_path / "out")
    assert result.steps == [STEP]
    text = told(designs[1], result)
    assert "The schematic was not changed: U1 pin 3 is hidden in the schematic. Make" in text
    assert f"- [ ] {STEP}" in text


@kicad
def test_a_crash_leaves_the_steps_and_no_files(designs, tmp_path):
    def crash(design, folder, original):
        folder.mkdir()
        raise RuntimeError("boom")

    result = patch_schematic(Modules(patch_kicad_sch=crash), *designs, tmp_path / "out")
    assert (result.reason, result.steps) == ("RuntimeError: boom", [STEP])
    assert not (tmp_path / "out").exists()


@kicad
def test_no_schematic_means_nothing_to_say(designs, tmp_path):
    (tmp_path / "in" / "enable_low.kicad_sch").unlink()
    assert patch_schematic(Modules(), *designs, tmp_path / "out") is None
    assert told(designs[1], None) == ""


@kicad
def test_new_erc_messages_are_shown_as_plain_text(designs):
    result = SchematicResult(changed=["a.kicad_sch"], erc=["Label <b>: *x*"])
    assert "- Label &lt;b&gt;: \\*x\\*" in told(designs[1], result)


class Sheets(World):
    """A fake schematic patcher that writes one sheet, and an ERC with a scripted answer."""

    def __init__(self, root, refuses=None, erc=(), **kw):
        self.patched, self.refuses, self.erc = [], refuses, erc
        d = design()
        d.source = str(root / "tiny.kicad_sch")
        super().__init__(**({"design": d, "check_fix": connect()} | kw))

    def patch(self, d, folder, original=None):
        if self.refuses:
            raise self.refuses
        self.patched.append(d)
        folder.mkdir()
        sheet = folder / "tiny.kicad_sch"
        sheet.write_text(f"U1.3 {d.part('U1').pin('3').net}")
        return SchematicPatch([sheet], [sheet], ["a net was renamed"])

    def new_erc(self, source, folder):
        if isinstance(self.erc, Exception):
            raise self.erc
        return list(self.erc)

    def modules(self):
        mine = {"patch_kicad_sch": self.patch, "new_erc": self.new_erc}
        return Modules(**super().modules()._overrides | mine)


async def test_a_run_writes_the_repaired_schematic(bench):
    world = Sheets(bench.root)
    engine, run = await bench.run(world)
    text = engine.report(run.id)
    assert run.status == "passed" and len(world.patched) == 1
    assert "Changed: tiny.kicad" in text and "ERC reports nothing new on it" in text
    assert "- a net was renamed" in text
    assert "ERC was not rerun" not in text
    made = bench.root / ".freppy/runs" / run.id / "schematic/tiny.kicad_sch"
    assert made.read_text() == "U1.3 VCC"
    assert (bench.root / "tiny.kicad_sch").read_text() == "(kicad_sch)"


async def test_a_run_names_new_erc_messages(bench):
    found = Finding(id="e", rule="erc_x", severity="error", title="Input not driven", detail="U1")
    engine, run = await bench.run(Sheets(bench.root, erc=[found]))
    text = engine.report(run.id)
    assert "ERC reports on the changed schematic, but not on yours:" in text
    assert "- Input not driven: U1" in text


@pytest.mark.parametrize("error", [ExportError("U1 is on a shared sheet."), OSError("disk full")])
async def test_a_refused_patch_leaves_steps_in_the_report(bench, error):
    engine, run = await bench.run(Sheets(bench.root, refuses=error))
    assert run.status == "passed"
    text = engine.report(run.id)
    kind = "" if isinstance(error, ExportError) else "OSError: "
    assert f"The schematic was not changed: {kind}{str(error).rstrip('.')}. Make these" in text
    assert "- [ ] In the schematic, connect U1 pin 3 to VCC" in text
    assert "ERC was not rerun on the repaired design" in text


@pytest.mark.parametrize("error", [IngestError("no KiCad"), RuntimeError("no KiCad")])
async def test_erc_that_cannot_run_does_not_stop_the_run(bench, error):
    engine, run = await bench.run(Sheets(bench.root, erc=error))
    assert run.status == "passed"
    text = engine.report(run.id)
    assert "The schematic with the repairs is in the folder" in text
    assert "ERC could not run on the changed schematic: no KiCad" in text
    assert "ERC was not rerun on the repaired design" in text


async def test_nothing_is_written_without_a_repair_or_a_schematic(bench):
    world = Sheets(bench.root, check_fix=None)
    await bench.run(world)
    assert world.patched == []
    world = Sheets(bench.root)
    world.design.source = str(bench.root / "gone.kicad_pcb")
    engine, run = await bench.run(world)
    assert world.patched == []
    assert "The schematic was" not in engine.report(run.id)
