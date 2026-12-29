from __future__ import annotations

import asyncio
import math

import author_fakes as f
import pytest

from freppy.author import Toolkit, build
from freppy.author.plan import NetlistReply, Plan, PlanPart, apply_netlist
from freppy.author.symbols import load_symbol, search_symbols, symbol_dirs
from freppy.author.toolkit import place_pads, realise
from freppy.ingest.kicad_cli import KicadCliMissing, find_kicad_cli
from freppy.machine import get_machine
from freppy.models import Pad, PartShape, Placement
from freppy.review import FakeWorker

# Datasheets come from the network, so these tests go without.
OFFLINE = Toolkit(gather_facts=f.no_facts, facts_notes=f.nothing)
needs_kicad = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")

SPEC = f.SPEC | {
    "parts": [
        f.need("U1", "ATtiny412"),
        f.need("C1", "C", footprints=["C_0603_1608Metric"]),
        f.need("R1", "R", footprints=["R_0603_1608Metric"]),
        f.need("D1", "LED", footprints=["LED_0805_2012Metric"]),
        f.need("J1", "Conn_01x03", footprints=["PinHeader_1x03_P2.54mm_Vertical"]),
    ]
}
NETS = {
    "VCC": ["U1.VCC", "C1.1", "J1.2"],
    "GND": ["U1.GND", "C1.2", "J1.3", "D1.K"],
    "UPDI": ["U1.PA0", "J1.1"],
    "LED": ["U1.PA3", "R1.1"],
    "LED_A": ["R1.2", "D1.A"],
}


def blinky():
    return FakeWorker(
        f.replies(
            spec=SPEC, netlist=f.netlist(NETS, no_connect=["U1.PA1", "U1.PA2", "U1.PA6", "U1.PA7"])
        )
    )


@needs_kicad
def test_symbols_give_pin_names_and_types():
    hit = search_symbols("ATtiny412")[0]
    assert hit.footprint.startswith("Package_SO:SOIC-8")
    pins = {p.number: p for p in load_symbol(hit.source).pins}
    assert pins["1"].name == "VCC" and pins["1"].etype == "power_in"
    assert "PA0" in pins["6"].name and len(pins) == 8


@needs_kicad
def test_symbol_that_extends_another_keeps_its_own_footprint():
    symbol = load_symbol("Regulator_Linear:AMS1117-3.3")
    assert {p.number: p.name for p in symbol.pins} == {"1": "GND", "2": "VO", "3": "VI"}
    assert "SOT-223" in symbol.footprint


@needs_kicad
async def test_real_modules_build_a_board_that_kicad_accepts(tmp_path):
    machine = get_machine("jlcpcb-2layer")
    found = await build(f.SPEC_TEXT, machine, blinky(), candidates=6, jobs=0,
                        toolkit=OFFLINE)  # fmt: skip
    assert found[0].legal, [x.title for x in found[0].findings]
    try:
        find_kicad_cli()
    except KicadCliMissing:
        return
    from freppy.engine.drc import export_and_check
    from freppy.engine.modules import Modules

    design = next(c.design for c in found if c.legal and c.design.board.zones)
    assert all(p.label for p in design.parts)
    board = tmp_path / "drc" / "b.kicad_pcb"
    said, _ = await asyncio.to_thread(export_and_check, Modules(), design, board, machine)
    assert [x.title for x in said if x.severity != "info"] == []


@needs_kicad
async def test_real_search_is_repeatable_across_processes():
    machine = get_machine("jlcpcb-2layer")
    one = await build(f.SPEC_TEXT, machine, blinky(), candidates=9, jobs=2, toolkit=OFFLINE)
    two = await build(f.SPEC_TEXT, machine, blinky(), candidates=9, jobs=0, toolkit=OFFLINE)
    assert len(one) == 9 and one[0].legal
    assert [c.model_dump() for c in one] == [c.model_dump() for c in two]


@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_realised_pads_sit_where_the_solver_put_them(side, rotation):
    from freppy.author.explore import Variant
    from freppy.author.schemas import Idea, Rule
    from freppy.frep import solve

    shape = PartShape(
        name="odd", source="odd",
        pads=[Pad(ref="", number="1", x=0, y=0, width=1, height=0.6, layers=["F.Cu", "F.Mask"]),
              Pad(ref="", number="2", x=4, y=1.5, width=1, height=0.6, rotation=30,
                  layers=["F.Cu", "F.Mask"])],
        courtyard=[(-1, -1), (5, -1), (5, 3), (-1, 3)],
    )  # fmt: skip
    part = PlanPart(ref="U1", value="", source="odd", shape=shape)
    plan = Plan(title="t", parts=[part, part.model_copy(update={"ref": "U2"})], width=30, height=30)
    plan, errors = apply_netlist(
        plan, NetlistReply.model_validate(f.netlist({"A": ["U1.1", "U2.1"], "B": ["U1.2", "U2.2"]},
                                                    no_connect=[]))
    )  # fmt: skip
    assert not errors
    idea = Idea(name="i", rationale="", rules=[Rule(kind="fixed", items=["U1"], x=10, y=12)])
    bottom = ["U1"] if side == "bottom" else []
    variant = Variant(width=30, height=30, rotations={"U1": rotation}, bottom=bottom)
    solved = solve(Toolkit().make_program(plan, idea, variant, f.MACHINE))
    real = realise(plan, solved)
    theirs = {(p.ref, p.number): p for p in solved.board.pads}
    assert real.part("U1").placement.side == side
    for pad in real.board.pads:
        other = theirs[pad.ref, pad.number]
        assert math.dist((pad.x, pad.y), (other.x, other.y)) < 1e-4
        assert pad.rotation % 180 == pytest.approx(other.rotation % 180)
        assert [n for n in pad.layers if n.endswith(".Cu")] == other.layers


def test_bottom_pads_turn_over():
    pad = Pad(ref="", number="1", x=1, y=2, width=1, height=1, rotation=30,
              layers=["F.Cu", "F.Paste"], polygons=[[(0, 0), (1, 0), (0, 1)]])  # fmt: skip
    part = PlanPart(ref="U1", value="", source="s",
                    shape=PartShape(name="n", source="s", pads=[pad]))  # fmt: skip
    placed = place_pads(part, Placement(x=10, y=10, side="bottom"), {})[0]
    assert (placed.x, placed.y, placed.rotation) == (11, 8, 330)
    assert placed.layers == ["B.Cu", "B.Paste"]
    assert placed.polygons == [[(0, 0), (1, 0), (0, -1)]]


def stacked_part():
    pads = [Pad(ref="", number=n, x=x, y=0, width=0.6, height=1, layers=["F.Cu"])
            for n, x in (("A1", 0), ("B12", 0), ("A4", 2))]  # fmt: skip
    return PlanPart(ref="J1", value="", source="s", shape=PartShape(name="n", source="s", pads=pads))


def test_pads_drawn_on_top_of_each_other_are_one_piece_of_copper():
    from freppy.author.circuit import touching_pads, unmakeable

    part = stacked_part()
    machine = get_machine("jlcpcb-2layer")
    part.joined = touching_pads(Toolkit(), part)
    assert part.joined == [["A1", "B12"]]
    assert unmakeable(Toolkit(), machine, part) == ""

    plan = Plan(title="t", parts=[part])
    split = f.netlist({"GND": ["J1.A1", "J1.A4"]}, no_connect=["J1.B12"])
    errors = apply_netlist(plan, NetlistReply.model_validate(split))[1]
    assert errors == ["J1: pads A1, B12 are one piece of copper, so they need the same net"]
    both = f.netlist({"GND": ["J1.A1", "J1.A4", "J1.B12"]}, no_connect=[])
    assert not apply_netlist(plan, NetlistReply.model_validate(both))[1]


@needs_kicad
@pytest.mark.parametrize("name", ["HRO_TYPE-C-31-M-12", "GCT_USB4105-xx-A_16P_TopMnt_Horizontal"])
def test_common_usb_c_receptacles_can_be_made(name):
    from freppy.author.circuit import touching_pads, unmakeable
    from freppy.parts import load_part

    shape = load_part(f"Connector_USB:USB_C_Receptacle_{name}")
    part = PlanPart(ref="J1", value="", source="s", shape=shape)
    part.joined = touching_pads(Toolkit(), part)
    assert unmakeable(Toolkit(), get_machine("jlcpcb-2layer"), part) == ""


def test_symbol_starts_match_the_pattern_they_replace():
    from freppy.author.symbols import _START, _starts

    text = (
        '(kicad_symbol_lib\n\t(symbol "A"\n\t\t(symbol "A_0_1")\n\t\t(text "(symbol \\"X\\"")\n\t)\n'
        '  (symbol "B"\n    (symbol "B_1_1")\n    (note "x (symbol ")\n  )\n (symbol "C")\n'
        '\t(symbol "D\\"q")\n(symbol "E")\n)'
    )
    wanted = [(m.start(), m[1]) for m in _START.finditer(text)]
    assert [name for _, name in wanted] == ["A", "B", 'D\\"q']
    assert [(m.start(), m[1]) for m in _starts(text)] == wanted
