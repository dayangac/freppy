from __future__ import annotations

import asyncio
import json

import author_fakes as f
import pytest

from freppy.author import Toolkit, build
from freppy.author.gaps import VOLTAGE_RULES
from freppy.author.symbols import symbol_dirs
from freppy.engine.drc import export_and_check
from freppy.engine.modules import Modules
from freppy.ingest.kicad_cli import KicadCliMissing, find_kicad_cli
from freppy.machine import get_machine, with_layers
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin, Track, Zone
from freppy.review import FakeWorker

OFFLINE = Toolkit(gather_facts=f.no_facts, facts_notes=f.nothing)
FAB = get_machine("jlcpcb-2layer")


def has_kicad():
    try:
        return bool(find_kicad_cli())
    except KicadCliMissing:
        return False


needs_kicad = pytest.mark.skipif(not (symbol_dirs() and has_kicad()), reason="KiCad is not installed")
NEEDS = {"J1": ("Screw_Terminal_01x02", "TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"), "R1": ("R", "R_1206_3216Metric"),
         "R2": ("R", "R_1206_3216Metric"), "D1": ("LED", "LED_0805_2012Metric"),
         "J2": ("Conn_01x03", "PinHeader_1x03_P2.54mm_Vertical")}  # fmt: skip


def worker(volts):
    """A divider and a lamp on a net whose voltage only the plan knows."""
    nets = {"FEED": ["J1.1", "R1.1", "R2.1"], "GND": ["J1.2", "D1.K", "J2.3"],
            "LAMP": ["R1.2", "D1.A", "J2.1"], "SENSE": ["R2.2", "J2.2"]}  # fmt: skip
    parts = [f.need(r, q, footprints=[p]) for r, (q, p) in NEEDS.items()]
    currents = [{"net": "FEED", "amps": 0.5, "volts": volts, "basis": "stated"}]
    return FakeWorker(f.replies(
        spec=f.SPEC | {"parts": parts, "width": 40, "height": 30}, parts=f.picks(list(NEEDS)),
        netlist=f.netlist(nets, no_connect=[], currents=currents),
        layout={"demands": [], "ideas": [f.idea("one", f.rule("edge", "J1", edge="left"))]},
    ))  # fmt: skip


async def boards(volts):
    return await build("A lamp on a feed, 40x30 mm", FAB, worker(volts), candidates=4, jobs=0, toolkit=OFFLINE)


@needs_kicad
@pytest.mark.parametrize(("volts", "gap"), [(48, 0.64), (180, 1.25)])
async def test_a_build_keeps_the_gap_and_kicad_agrees(tmp_path, volts, gap):
    best = (await boards(volts))[0]
    assert best.legal, [x.title for x in best.findings]
    assert next(n.volts for n in best.design.nets if n.name == "FEED") == volts
    assert [x.title for x in best.findings if x.rule == "voltage-spacing"] == []
    board = tmp_path / "drc" / "b.kicad_pcb"
    said, _ = await asyncio.to_thread(export_and_check, Modules(), best.design, board, FAB)
    assert [x.title for x in said if x.severity == "error"] == []
    nets = json.loads(board.with_suffix(".kicad_pro").read_text())["net_settings"]
    name = nets["netclass_assignments"]["FEED"][0]
    kept = next(c["clearance"] for c in nets["classes"] if c["name"] == name)
    assert kept == gap


@needs_kicad
@pytest.mark.parametrize("layers", [1, 2, 4])
async def test_a_poured_area_stays_away_though_a_part_has_closer_pads(layers):
    machine = with_layers(FAB, layers)
    found = await build("A lamp on a feed, 40x30 mm", machine, worker(400), candidates=4, jobs=0, toolkit=OFFLINE,
                        layers=layers)  # fmt: skip
    assert found[0].legal and (layers == 1 or any(z.filled for z in found[0].design.board.zones))
    tight = [x for x in found[0].findings if x.rule == "voltage-spacing"]
    assert not [x.detail for x in tight if "fill" in x.detail]


@needs_kicad
async def test_a_low_voltage_build_has_nothing_of_it(tmp_path):
    best = (await boards(12))[0]
    assert best.legal and not [x for x in best.findings if x.rule in VOLTAGE_RULES]
    path = tmp_path / "b.kicad_pcb"
    Modules().write_kicad_pcb(best.design, path, FAB)
    nets = json.loads(path.with_suffix(".kicad_pro").read_text())["net_settings"]
    assert len(nets["classes"]) == 1 and "netclass_assignments" not in nets


def beside(net, source="author"):
    pads = [Pad(ref=r, number="1", net=n, x=x, y=5, width=1, height=1, drill=0.5, layers=["*.Cu"])
            for r, n, x in (("J1", net, 3), ("J2", net, 17), ("J3", "GND", 10))]  # fmt: skip
    tracks = [Track(net=net, x1=3, y1=5, x2=3, y2=3, width=0.2, layer="F.Cu"),
              Track(net=net, x1=3, y1=3, x2=17, y2=3, width=0.2, layer="F.Cu"),
              Track(net=net, x1=17, y1=3, x2=17, y2=5, width=0.2, layer="F.Cu"),
              Track(net="GND", x1=10, y1=5, x2=10, y2=3.4, width=0.2, layer="F.Cu")]  # fmt: skip
    return Design(
        name="t", format="kicad", source=source,
        parts=[Part(ref=p.ref, value="", pins=[Pin(number="1", net=p.net)]) for p in pads],
        nets=[Net(name=n, nodes=[Node(ref=p.ref, pin="1") for p in pads if p.net == n]) for n in (net, "GND")],
        board=Board(outline=[[(0, 0), (20, 0), (20, 10), (0, 10)]], layers=["F.Cu", "B.Cu"], pads=pads,
                    tracks=tracks),
    )  # fmt: skip


@needs_kicad
@pytest.mark.parametrize(("net", "source", "bad"), [("+180V", "author", True), ("+5V", "author", False),
                                                    ("+180V", "elsewhere", False)])  # fmt: skip
def test_kicad_judges_the_gap_on_a_board_that_freppy_made(tmp_path, net, source, bad):
    said, _ = export_and_check(Modules(), beside(net, source), tmp_path / "a" / "b.kicad_pcb", FAB)
    assert ("drc_clearance" in {x.rule for x in said}) == bad


@needs_kicad
def test_kicad_fills_an_area_no_nearer_than_that(tmp_path):
    from freppy.author.filled import fill
    from freppy.checks import run_checks

    design = beside("+180V")
    board = design.board.model_copy(update={
        "tracks": [], "zones": [Zone(net="GND", layers=["F.Cu", "B.Cu"], polygon=[(1, 1), (19, 1), (19, 9), (1, 9)])],
    })  # fmt: skip
    done = fill(design.model_copy(update={"board": board}), FAB)
    assert done.board.zones[0].filled["F.Cu"]
    assert not [x for x in run_checks(done, {}) if x.rule in VOLTAGE_RULES]
