import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from freppy.engine import Engine, Modules
from freppy.engine.drc import export_and_check
from freppy.engine.layout import Layout, changed_nets, pending, rip_up
from freppy.export import fill_zones, write_kicad_pcb
from freppy.ingest import apply_edits, load, native_checks
from freppy.ingest.geometry import segment_gap
from freppy.ingest.pad_shapes import pad_loops
from freppy.machine import get_machine
from freppy.models import Cite, EditOp, Finding, Fix, Location, PartFacts, PinFact, RunConfig, Zone

BOARD = Path(__file__).parent / "boards" / "enable_low"
SHEET = "https://www.ti.com/lit/ds/symlink/tlv755p.pdf"
EDIT = EditOp(op="connect", ref="U1", pin="3", net="VIN")
pytestmark = pytest.mark.skipif(not Modules().kicad(), reason="needs KiCad")


@pytest.fixture
def board(tmp_path):
    shutil.copytree(BOARD, tmp_path / "enable_low")
    return tmp_path / "enable_low" / "enable_low.kicad_pro"


def titles(design, path):
    write_kicad_pcb(design, path, get_machine("generic-fab"))
    return {f.rule for f in native_checks(path) if f.severity == "error"}


def test_the_board_hides_its_fault_from_kicad(board):
    assert [f.title for f in native_checks(board) if f.severity != "info"] == []
    assert load(board).part("U1").pin("3").net == "GND"


def test_drc_notices_a_circuit_fix_without_new_copper(board, tmp_path):
    before = load(board)
    after = apply_edits(before, [EDIT])
    assert titles(before, tmp_path / "before.kicad_pcb") == set()
    assert titles(after, tmp_path / "stale.kicad_pcb")
    nets = changed_nets(before, after)
    assert nets == {"GND", "VIN"}
    ripped = titles(rip_up(after, nets), tmp_path / "ripped.kicad_pcb")
    assert "drc_unconnected_items" in ripped


def add_ground_plane(board, tmp_path):
    design = load(board)
    corners = [(100.5, 100.5), (137.5, 100.5), (137.5, 119.5), (100.5, 119.5)]
    design.board.zones = [Zone(net="GND", layers=["B.Cu"], polygon=corners)]
    raw, filled = tmp_path / "raw.kicad_pcb", tmp_path / "filled.kicad_pcb"
    write_kicad_pcb(design, raw)
    fill_zones(raw, filled)
    shutil.copyfile(filled, board.with_suffix(".kicad_pcb"))


@pytest.mark.parametrize("plane", [False, True])
async def test_wrong_pin_is_carried_through_to_checked_copper(board, tmp_path, plane):
    """Only the model is scripted; loading, routing, export and DRC are real."""
    if plane:
        add_ground_plane(board, tmp_path)
    cite = Cite(source=SHEET, page=12, quote="The enable pin (EN) is active high.")
    claim = Finding(
        id="en-low",
        rule="review.enable",
        severity="error",
        title="EN is tied to GND, so the regulator stays off",
        detail="EN is active high.",
        locations=[Location(ref="U1", pin="3", net="GND")],
        evidence=[cite],
        origin="review",
    )

    async def gather_facts(design, worker, cache):
        pin = PinFact(number="3", name="EN", requirement="Drive high to enable.", cite=cite)
        return {"U1": PartFacts(mpn="TLV75533PDBV", pins=[pin], source=SHEET)}

    async def review(design, facts, worker):
        return [claim]

    async def verify(design, facts, findings, worker):
        low = design.part("U1").pin("3").net == "GND"
        status = "open" if low else "dismissed"
        known = {"status": status, "proof": "datasheet"}
        return [Finding(**f.model_dump(exclude=set(known)), **known) for f in findings]

    async def propose_fix(design, facts, finding, worker):
        return Fix(summary="Tie EN to VIN", edits=[EDIT])

    modules = Modules(
        gather_facts=gather_facts,
        review=review,
        verify=verify,
        propose_fix=propose_fix,
        make_worker=lambda config: None,
    )
    source = {p.name: p.read_bytes() for p in board.parent.iterdir()}
    engine = Engine(tmp_path, modules)
    run = engine.create_run(board, RunConfig(require_approval=False))
    engine.start(run.id)
    run = await engine.wait(run.id)

    assert (run.status, run.needs_repairs, run.error) == ("passed", True, None)
    assert run.repairs[0].reason.startswith("circuit and layout fixed: rerouted GND, VIN")
    assert {p.name: p.read_bytes() for p in board.parent.iterdir()} == source
    repaired = engine.design(run.id, "repaired", fills=True)
    assert pending(repaired) == []
    assert [bool(z.filled) for z in repaired.board.zones] == [True] * plane
    copy = tmp_path / ".freppy/runs" / run.id / "board" / "repaired.kicad_pcb"
    fixed = load(copy)
    assert next(p for p in fixed.board.pads if (p.ref, p.number) == ("U1", "3")).net == "VIN"
    assert [f for f in native_checks(copy) if f.severity == "error"] == []
    drawn = load(tmp_path / ".freppy/runs" / run.id / "schematic" / "enable_low.kicad_sch")
    assert drawn.part("U1").pin("3").net == "VIN"
    assert "The schematic with the repairs is in the folder" in engine.report(run.id)
    kept = [t for t in load(board).board.tracks if t.net in ("+3V3", "LED_A")]
    assert all(t in fixed.board.tracks for t in kept)


def rules(clearance):
    """Project settings as KiCad saves them, with one clearance for every net."""
    default = {"name": "Default", "priority": 2147483647, "clearance": clearance}
    return {
        "board": {"design_settings": {"rules": {"min_clearance": 0.1}}},
        "meta": {"filename": "enable_low.kicad_pro", "version": 3},
        "net_settings": {"classes": [default], "meta": {"version": 4}},
    }


def copper_gap(design):
    """Smallest distance from the filled plane to a pad of another net on that layer."""
    fill = [loop for z in design.board.zones for loop in z.filled["B.Cu"]]
    loops = [
        loop
        for pad in design.board.pads
        if pad.net != "GND" and "B.Cu" in pad.layers
        for loop in pad_loops(pad)
    ]
    return min(
        segment_gap(a, b, edge)
        for edge in fill
        for loop in loops
        for a, b in zip(loop, loop[1:] + loop[:1], strict=True)
    )


@pytest.mark.parametrize("clearance", [0.3, 0.9])
def test_zones_are_filled_with_the_rules_of_the_project(board, tmp_path, clearance):
    add_ground_plane(board, tmp_path)
    board.write_text(json.dumps(rules(clearance)))
    design = load(board)
    ctx = SimpleNamespace(
        design=design, modules=Modules(), store=SimpleNamespace(dir=tmp_path / "run"), facts={}
    )
    layout = Layout(ctx)
    layout._drc_sync(design, get_machine("generic-fab"), "original")
    layout._drc_sync(apply_edits(design, [EDIT]), get_machine("generic-fab"), "repaired")
    made = tmp_path / "run" / "board"
    original = made / "original" / "board.kicad_pcb"
    assert original.read_bytes() == board.with_suffix(".kicad_pcb").read_bytes()
    gap = copper_gap(load(made / "repaired" / "board.kicad_pcb"))
    assert gap == pytest.approx(clearance, abs=0.02)


def test_custom_rules_of_the_project_shape_the_fill(board, tmp_path):
    add_ground_plane(board, tmp_path)
    rule = '(version 1)\n(rule wide (condition "A.Type == \'Zone\'") (constraint clearance (min 1.5mm)))\n'
    board.with_suffix(".kicad_dru").write_text(rule)
    design = load(board)
    path = tmp_path / "out" / "board.kicad_pcb"
    export_and_check(Modules(), design, path, get_machine("generic-fab"), board)
    assert copper_gap(load(path)) == pytest.approx(1.5, abs=0.02)
