from __future__ import annotations

from dataclasses import replace

import pytest

from freppy.engine import Engine
from freppy.engine.drc import export
from freppy.features.edit.context import Context, gaps_in_file, gaps_of
from freppy.features.edit.desk import Desk
from freppy.features.edit.ops import Move, Route
from freppy.features.edit.session import Session
from freppy.features.source import Source
from freppy.machine import get_machine
from freppy.models import Board, Design, Net, Node, Part, Placement, Track
from freppy.parts import load_part

from .boards import resistor

# KiCad's footprint asks for 0.2 mm around its pads; the machine for less.
CHIP = "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm"
MACHINE = get_machine("jlcpcb-2layer").model_copy(update={"min_gap": 0.127})


def chip_board() -> Design:
    """An HTSSOP-16 between two resistors, with a track of R2 0.15 mm above its upper pins."""
    nets = {"1": "A", "16": "B"}
    pads = [
        p.model_copy(update={"ref": "U1", "x": p.x + 14, "y": p.y + 11, "net": nets.get(p.number)})
        for p in load_part(CHIP).pads
    ]
    top = min(p.y - p.height / 2 for p in pads if p.number == "1")
    r1, p1 = resistor("R1", 5, 11, ("D", "A"))
    r2, p2 = resistor("R2", 23, 11, ("B", "D"))
    pads += p1 + p2
    y = round(top - 0.15 - 0.1, 4)
    track = Track(x1=10, y1=y, x2=12, y2=y, width=0.2, layer="F.Cu", net="D")
    named = [
        Net(name=n, nodes=[Node(ref=p.ref, pin=p.number) for p in pads if p.net == n]) for n in "ABD"
    ]
    board = Board(layers=["F.Cu", "B.Cu"], outline=[[(0, 0), (28, 0), (28, 22), (0, 22)]],
                  pads=pads, tracks=[track])  # fmt: skip
    chip = Part(ref="U1", value="DRV", footprint=CHIP, placement=Placement(x=14, y=11))
    return Design(name="chip", format="kicad", source="chip.kicad_pcb", parts=[chip, r1, r2], nets=named, board=board)


def session(design: Design) -> Session:
    return Session(design, Context(MACHINE, "build", asked=gaps_of(design)))


def crowded(s: Session) -> list:
    return [f for f in s.verdict.errors if f.rule == "author.own-clearance"]


def test_copper_nearer_than_the_footprint_allows_is_an_error():
    s = session(chip_board())
    assert [f.locations[0].ref for f in crowded(s)] == ["U1"]


def test_a_part_moved_beside_a_track_pushes_it_out_of_its_own_room():
    design = chip_board()
    chip_at = {"U1": 4.0}
    design.board.pads = [
        p.model_copy(update={"y": p.y + chip_at.get(p.ref, 0)}) for p in design.board.pads
    ]
    design.parts[0].placement = Placement(x=14, y=15)
    s = session(design)
    assert not crowded(s)
    s.do(Move(refs=["U1"], dy=-4))
    assert not crowded(s)


def test_new_tracks_keep_the_room_of_the_footprint():
    design = chip_board()
    design.board.tracks = []
    s = session(design)
    s.do(Route())
    assert s.verdict.finished
    for dy in (1.5, -3, 0.7):
        s.do(Move(refs=["U1"], dy=dy))
        assert not s.verdict.missing and not crowded(s)


@pytest.mark.parametrize("asks", [True, False])
async def test_a_users_board_is_held_to_the_footprints_in_its_file(tmp_path, asks):
    engine = Engine(tmp_path)
    path = tmp_path / "made" / "chip.kicad_pcb"
    export(engine.modules, chip_board(), path, MACHINE)
    if not asks:
        path.write_text(path.read_text().replace("(clearance 0.2)", ""))
    _, s = await Desk(engine).open(Source(design_path="made/chip.kicad_pcb"))
    assert bool(gaps_in_file(s.state(0).design).get(("U1", "1"))) is asks
    assert bool(s.ctx.gaps) is (asks and s.ctx.machine.min_gap < 0.2)


def test_the_router_is_told_what_the_footprints_ask_for():
    design = chip_board()
    design.board.tracks = []
    s = session(design)
    told, route = [], s.ctx.toolkit.route

    def spy(*args, **options):
        told.append(options.get("own_gaps"))
        return route(*args, **options)

    s.ctx.toolkit = replace(s.ctx.toolkit, route=spy)
    s.do(Route())
    assert told and all(t[("U1", "1")] == 0.2 for t in told)


def test_parts_dragged_onto_each_other_are_judged_and_not_a_crash():
    design = chip_board()
    # Round copper on other copper has a gap below zero.
    design.board.pads = [
        p if p.ref == "U1" else p.model_copy(update={"shape": "circle", "height": 1})
        for p in design.board.pads
    ]
    s = session(design)
    for ref, dx in (("R1", 9), ("R2", -17.5), ("U1", 8)):
        assert s.attempt(Move(refs=[ref], dx=dx))["findings"]
        s.do(Move(refs=[ref], dx=dx))
        assert not s.verdict.finished
        s.undo()
