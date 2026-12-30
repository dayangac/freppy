from __future__ import annotations

import asyncio

import author_fakes as f
import pytest

from freppy.author import Toolkit, build
from freppy.author.gaps import CONTACT_GAPS
from freppy.author.symbols import symbol_dirs
from freppy.checks.circuit import Circuit
from freppy.checks.contacts import contact_nets
from freppy.checks.spacing import weakest
from freppy.engine.drc import export_and_check
from freppy.engine.modules import Modules
from freppy.ingest.kicad_cli import KicadCliMissing, find_kicad_cli
from freppy.machine import get_machine, with_layers
from freppy.review import FakeWorker

OFFLINE = Toolkit(gather_facts=f.no_facts, facts_notes=f.nothing)
FAB = get_machine("jlcpcb-2layer")


def has_kicad():
    try:
        return bool(find_kicad_cli())
    except KicadCliMissing:
        return False


pytestmark = pytest.mark.skipif(not (symbol_dirs() and has_kicad()), reason="KiCad is not installed")
NEEDS = {"K1": ("G5LE-1", "Relay_SPDT_Omron-G5LE-1"),
         "J1": ("Conn_01x03", "PinHeader_1x03_P2.54mm_Vertical"),
         "J2": ("Screw_Terminal_01x03", "TerminalBlock_Phoenix_MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal"),
         "D1": ("D", "D_SOD-123"), "Q1": ("BC817", "SOT-23"), "R1": ("R", "R_0603_1608Metric")}  # fmt: skip
NETS = {"+5V": ["K1.5", "D1.K", "J1.1"], "GND": ["J1.2", "Q1.E"], "IN": ["J1.3", "R1.1"],
        "BASE": ["R1.2", "Q1.B"], "COIL": ["K1.2", "D1.A", "Q1.C"],
        "K1_COM": ["K1.1", "J2.1"], "K1_NO": ["K1.3", "J2.2"], "K1_NC": ["K1.4", "J2.3"]}  # fmt: skip


def worker(width, height, volts):
    parts = [f.need(r, q, footprints=[p]) for r, (q, p) in NEEDS.items()]
    known = [{"net": n, "amps": 1, "volts": volts, "basis": "stated"} for n in NETS if n[0] == "K"] if volts else []
    return FakeWorker(f.replies(
        spec=f.SPEC | {"parts": parts, "width": width, "height": height}, parts=f.picks(list(NEEDS)),
        netlist=f.netlist(NETS, no_connect=[], currents=known),
        layout={"demands": [], "ideas": [f.idea("one", f.rule("edge", "J2", edge="right"))]},
    ))  # fmt: skip


async def boards(layers=2, width=60, height=40, volts=None):
    return await build(f"A relay board, {width}x{height} mm", with_layers(FAB, layers), worker(width, height, volts),
                       candidates=3, jobs=0, toolkit=OFFLINE, layers=layers)  # fmt: skip


def gap_of(design):
    return weakest(design, contact_nets(Circuit(design, {}))["K1"])


@pytest.mark.parametrize("layers", [1, 2, 4])
@pytest.mark.parametrize("volts", [None, 12])
async def test_all_copper_stays_away_from_the_contacts(tmp_path, layers, volts):
    best = (await boards(layers, volts=volts))[0]
    assert best.legal, [x.title for x in best.findings]
    # One layer leaves less choice.
    least = CONTACT_GAPS[layers == 1] - 0.02
    assert best.metrics["contact_gap"] >= least
    filled = {name for z in best.design.board.zones for name in z.filled}
    assert layers == 1 or filled
    assert ("In1.Cu" in filled) == (layers == 4)
    assert gap_of(best.design).gap >= least
    told = [x for x in best.findings if x.rule == "contact-spacing"]
    assert [x.severity for x in told] == ([] if volts else ["info"])
    assert not [x for x in best.findings if x.rule == "route.close"]
    said, _ = await asyncio.to_thread(
        export_and_check, Modules(), best.design, tmp_path / "a" / "b.kicad_pcb", with_layers(FAB, layers)
    )
    assert [x.title for x in said if x.severity == "error"] == []


async def test_a_small_board_is_still_built():
    best = (await boards(width=38, height=26))[0]
    assert best.legal, [x.title for x in best.findings]
    assert not [x for x in best.findings if x.rule == "route.close"]
    near = gap_of(best.design)
    assert near.gap >= 2.4 or "fill" not in {s.kind for s in near.shapes}


async def test_the_measure_is_absent_without_such_parts():
    found = await build(f.SPEC_TEXT, FAB, FakeWorker(f.replies()), candidates=2, jobs=0, toolkit=OFFLINE)
    assert all("contact_gap" not in c.metrics for c in found)


async def test_a_new_board_edge_keeps_the_planes_away():
    from freppy.author.copper import INNER
    from freppy.author.planes import set_planes

    design = (await boards(4))[0].design
    again = set_planes(design, with_layers(FAB, 4))
    before, after = (
        sorted((z.net, z.layers, z.polygon) for z in d.board.zones if set(z.layers) <= set(INNER)) for d in (design, again)
    )  # fmt: skip
    assert before == after and any(len(polygon) > 4 for _, _, polygon in after)


def test_an_area_on_a_triac_tab_and_ground_keep_their_distance():
    from freppy.author.pour import Ground
    from freppy.models import Board, Design, Pad, Part, Pin

    pins = [Pin(number=n, name=k, net=net) for n, k, net in (("1", "A1", "L"), ("2", "A2", "M"), ("3", "G", "GATE"))]
    parts = [Part(ref="Q1", value="BT136", pins=pins), Part(ref="R1", value="1k", pins=[Pin(number="1", net="GND")])]
    pads = [Pad(ref=p.ref, number=n.number, net=n.net, x=x, y=10, width=1, height=1, layers=["F.Cu"])
            for (p, n), x in zip([(p, n) for p in parts for n in p.pins], (5, 8, 11, 20), strict=True)]  # fmt: skip
    board = Board(outline=[[(0, 0), (30, 0), (30, 20), (0, 20)]], layers=["F.Cu", "B.Cu"], pads=pads)
    design = Design(name="t", format="kicad", source="author", parts=parts, board=board)
    state = Ground(design, FAB, (1, 1, 29, 19), ["F.Cu", "B.Cu"])
    assert state.boxes("F.Cu", "GND") == [(x - 3, 7, x + 3, 13) for x in (5, 8)]
    assert state.boxes("F.Cu", "M", "Q1") == [(17, 7, 23, 13)]
    assert state.boxes("B.Cu", "GND") == []
