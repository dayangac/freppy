from __future__ import annotations

import math

import author_fakes as f
import pytest

from freppy.author import build
from freppy.author.ampacity import thin_copper, widths_for
from freppy.author.copper import compare, planes_of, wrong_layers
from freppy.author.edge import size_of, with_edge
from freppy.author.errors import finding
from freppy.author.evaluate import Job, evaluate, judge
from freppy.author.filled import _like
from freppy.author.labels import under_parts
from freppy.author.plan import Plan, PlanPart
from freppy.author.planes import add_planes, plane_nets, set_planes, split_planes
from freppy.author.schemas import Idea, Rule
from freppy.author.toolkit import Toolkit, Variant, _pairs, on_back
from freppy.machine import get_machine, with_layers
from freppy.models import (
    Board,
    Design,
    Location,
    Outline,
    Pad,
    Part,
    PartShape,
    Pin,
    Placement,
    Track,
    Via,
    Zone,
)
from freppy.review import FakeWorker
from freppy.route import verify

FAB = get_machine("jlcpcb-2layer")
IDEA = Idea(name="i", rationale="", rules=[])


def pads(layers, *spots, drill=None):
    return [Pad(ref="", number=str(n), x=x, y=y, width=1.2, height=1.2, drill=drill, layers=layers)
            for n, (x, y) in enumerate(spots, 1)]  # fmt: skip


def part(ref, *spots, drill=None):
    court = [(-1.2, -1.2), (max(x for x, _ in spots) + 1.2, -1.2),
             (max(x for x, _ in spots) + 1.2, max(y for _, y in spots) + 1.2),
             (-1.2, max(y for _, y in spots) + 1.2)]  # fmt: skip
    shape = PartShape(name="p", source="s", pads=pads(["*.Cu" if drill else "F.Cu"], *spots, drill=drill),
                      courtyard=court)  # fmt: skip
    return PlanPart(ref=ref, value="", role="part", source="s", shape=shape)


def crossing():
    """Four parts whose nets cannot all be joined on one side without a crossing."""
    square = [(0, 0), (3, 0), (3, 3), (0, 3)]
    parts = [part("U1", *square), part("U2", *square), part("J1", (0, 0), (2.54, 0), drill=0.7)]
    nets = {
        "GND": [("U1", "1"), ("U2", "3"), ("J1", "1")], "+5V": [("U1", "2"), ("U2", "4"), ("J1", "2")],
        "A": [("U1", "3"), ("U2", "1")], "B": [("U1", "4"), ("U2", "2")],
    }  # fmt: skip
    return with_edge(Plan(title="t", parts=parts, nets=nets), Outline())


def boards(plan, layers, count=3, **options):
    machine = with_layers(FAB, layers)
    return [
        evaluate(plan, [IDEA], machine, Toolkit(),
                 Job(id=f"c{n}", variant=Variant(width=24, height=22, seed=n, **options)))
        for n in range(count)
    ]  # fmt: skip


# One layer


def test_one_layer_has_copper_on_one_side_and_no_vias():
    legal = [c for c in boards(crossing(), 1) if c.legal]
    assert legal
    for c in legal:
        board = c.design.board
        assert not board.vias and len({t.layer for t in board.tracks}) == 1
        assert c.metrics["wire_links"] == sum(p.value == "wire link" for p in c.design.parts)
        assert not verify(c.design, with_layers(FAB, 1), None, [])[1]


def test_on_one_layer_only_leaded_parts_stand_on_the_far_side():
    plan, machine = crossing(), with_layers(FAB, 1)
    idea = Idea(name="i", rationale="", rules=[Rule(kind="bottom", items=["U1"])])
    variant = Variant(width=24, height=22, bottom=["U2"])
    assert on_back(plan, idea, variant, machine) == {"J1"}
    assert on_back(plan, idea, variant, FAB) == {"U1", "U2"}
    only = plan.model_copy(update={"parts": [plan.part("J1")]})
    assert on_back(only, idea, variant, machine) == set()


def linked(where=(10, 2)):
    plan = Plan(title="t", parts=[part("R1", (0, 0)), part("R2", (0, 0))],
                nets={"A": [("R1", "1"), ("R2", "1")]})  # fmt: skip
    spots = {"R1": (2, 2), "R2": (18, 2)}
    parts = [Part(ref=r, value="", pins=[Pin(number="1", net="A")], placement=Placement(x=x, y=y))
             for r, (x, y) in spots.items()]  # fmt: skip
    parts.append(Part(ref="W1", value="wire link", joined=[["1", "2"]],
                      pins=[Pin(number=n, net="A") for n in "12"]))  # fmt: skip
    copper = [Pad(ref=r, number="1", net="A", x=x, y=y, width=1.2, height=1.2, layers=["F.Cu"])
              for r, (x, y) in spots.items()]  # fmt: skip
    copper += [Pad(ref="W1", number=n, net="A", x=x, y=y, width=1.6, height=1.6, shape="circle",
                   drill=0.8, layers=["F.Cu"]) for n, (x, y) in (("1", (3, 2)), ("2", where))]  # fmt: skip
    board = Board(outline=[[(0, 0), (20, 0), (20, 4), (0, 4)]], pads=copper, layers=["F.Cu", "B.Cu"])
    return plan, Design(name="t", format="kicad", source="t", parts=parts, board=board, nets=[])


def test_a_wire_link_joins_what_its_landings_touch():
    plan, design = linked(where=(17, 2))
    assert not compare(plan, design, _pairs)
    loose = linked(where=(10, 2))[1]
    assert [x.rule for x in compare(plan, loose, _pairs)] == ["author.copper-open"]


def test_a_landing_under_a_part_is_an_error():
    plan, design = linked(where=(17.5, 2))
    assert {x.title for x in under_parts(plan, design)} == {
        "Wire link W1 ends under R1", "Wire link W1 ends under R2"
    }  # fmt: skip


# Four layers


def test_the_planes_are_ground_and_the_main_supply():
    plan = crossing()
    assert plane_nets(plan) == ["GND", "+5V"]
    signals = plan.model_copy(update={"nets": {"GND": plan.nets["GND"], "A": plan.nets["A"]}})
    assert plane_nets(signals) == ["GND", "GND"]
    assert plane_nets(plan.model_copy(update={"nets": {"A": plan.nets["A"]}})) == []


def test_four_layers_keep_signals_outside_and_reach_the_planes_by_vias():
    machine = with_layers(FAB, 4)
    legal = [c for c in boards(crossing(), 4) if c.legal]
    assert legal
    for c in legal:
        board = c.design.board
        assert {t.layer for t in board.tracks} <= {"F.Cu", "B.Cu"}
        assert planes_of(board) == {"GND": {"In1.Cu"}, "+5V": {"In2.Cu"}}
        assert {"GND", "+5V"} <= {v.net for v in board.vias}
        for zone in board.zones:
            if zone.layers[0].startswith("In"):
                assert size_of(zone.polygon) == pytest.approx(size_of(board.outline[0]))
        for v in board.vias:
            for w in board.vias:
                if v.net != w.net:
                    gap = math.dist((v.x, v.y), (w.x, w.y)) - (v.size + w.size) / 2
                    assert gap >= machine.min_gap - 1e-6


def test_the_copper_check_counts_a_plane_only_for_holes_of_its_net():
    plan, design = linked()
    parts = [p for p in design.parts if p.ref != "W1"]
    copper = [p for p in design.board.pads if p.ref != "W1"]
    vias = [Via(net="A", x=x, y=2, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]) for x in (2.6, 17.4)]
    loop = design.board.outline[0]
    plane = Zone(net="A", layers=["In1.Cu"], polygon=loop)
    stack = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    board = design.board.model_copy(update={"pads": copper, "layers": stack})

    def judged(**changed):
        done = {"parts": parts, "board": board.model_copy(update=changed)}
        return [x.rule for x in compare(plan, design.model_copy(update=done), _pairs)]

    assert judged(vias=vias, zones=[plane]) == []
    assert judged(vias=vias) == ["author.copper-open"]
    assert judged(vias=vias[:1], zones=[plane]) == ["author.copper-open"]


def test_a_plane_cut_in_two_is_found():
    machine = with_layers(FAB, 4)
    loop = [(0, 0), (20, 0), (20, 10), (0, 10)]
    ends = [Via(net="GND", x=x, y=5, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]) for x in (2, 18)]
    wall = [Via(net="A", x=10, y=0.5 + 0.7 * n, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
            for n in range(14)]  # fmt: skip
    board = Board(outline=[loop], layers=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"], vias=ends + wall,
                  zones=[Zone(net="GND", layers=["In1.Cu"], polygon=loop)])  # fmt: skip
    design = Design(name="t", format="kicad", source="t", parts=[], board=board, nets=[])
    assert [x.rule for x in split_planes(design, machine)] == ["author.plane-split"]
    open_wall = board.model_copy(update={"vias": ends + wall[:9]})
    assert not split_planes(design.model_copy(update={"board": open_wall}), machine)


def test_a_pad_with_no_room_for_a_via_leaves_its_net_to_the_router():
    plan = Plan(title="t", parts=[part("R1", (0, 0))], nets={"GND": [("R1", "1")]})
    pad = Pad(ref="R1", number="1", net="GND", x=5, y=5, width=1.2, height=1.2, layers=["F.Cu"])
    cage = [pad.model_copy(update={"ref": "R2", "number": str(n), "net": "A", "x": 5 + x, "y": 5 + y,
                                   "width": w, "height": h})
            for n, (x, y, w, h) in enumerate(((0, 0.9, 2.4, 0.3), (0, -0.9, 2.4, 0.3),
                                              (0.9, 0, 0.3, 2.1), (-0.9, 0, 0.3, 2.1)))]  # fmt: skip
    board = Board(outline=[[(0, 0), (10, 0), (10, 10), (0, 10)]], pads=[pad, *cage])
    parts = [Part(ref="R1", value="", pins=[Pin(number="1", net="GND")])]
    design = Design(name="t", format="kicad", source="t", parts=parts, board=board, nets=[])
    done, joined = add_planes(plan, design, with_layers(FAB, 4), {})
    assert not joined and not done.board.vias
    free, joined = add_planes(
        plan, design.model_copy(update={"board": board.model_copy(update={"pads": [pad]})}),
        with_layers(FAB, 4), {},
    )  # fmt: skip
    assert joined == {"GND"} and len(free.board.vias) == 1
    assert all(not z.filled for z in set_planes(free).board.zones)


# Filled zones


def test_a_filled_zone_is_found_again_after_rounding():
    a = Zone(net="GND", layers=["F.Cu", "B.Cu"], polygon=[(0.005, -0.165), (5, 0), (5, 5)])
    b = a.model_copy(update={"polygon": [(5, 5), (0.004999, -0.16), (5, 0)], "layers": ["B.Cu", "F.Cu"]})
    assert _like(a, b)
    assert not _like(a, b.model_copy(update={"net": "A"}))
    assert not _like(a, b.model_copy(update={"polygon": [(1, 0), (5, 0), (5, 5)]}))



def test_a_board_with_wire_links_can_be_legal():
    found = finding("frep_unconnected", "Net A is split", locations=[Location(net="A")])
    other = finding("frep_unconnected", "Net B is split", locations=[Location(net="B")])
    plan, design = linked(where=(17, 2))
    tools = Toolkit(field_check=lambda *_: [found, other], machine_check=lambda *_: [])
    assert [x.title for x in judge(plan, design, FAB, tools)] == ["Net B is split"]


def test_a_board_without_the_chosen_layers_is_an_error():
    design = linked(where=(17, 2))[1]
    four, one = with_layers(FAB, 4), with_layers(FAB, 1)
    assert [x.rule for x in wrong_layers(design, four)] == ["author.layers"]
    assert not wrong_layers(design, FAB) and not wrong_layers(design, one)
    loop = design.board.outline[0]
    stack = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]

    def with_(**changed):
        return design.model_copy(update={"board": design.board.model_copy(update=changed)})

    planes = [Zone(net="A", layers=[n], polygon=loop) for n in stack[1:3]]
    assert not wrong_layers(with_(layers=stack, zones=planes), four)
    assert wrong_layers(with_(layers=stack, zones=planes[:1]), four)
    assert wrong_layers(with_(layers=stack, zones=planes), FAB)
    via = Via(net="A", x=5, y=2, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
    assert wrong_layers(with_(vias=[via]), one)
    back = Track(net="A", x1=1, y1=1, x2=2, y2=1, width=0.2, layer="B.Cu")
    assert wrong_layers(with_(tracks=[back]), one)


async def test_a_circuit_that_one_layer_cannot_carry_says_so():
    def route(design, machine, **more):
        done = f.route(design, machine)
        if machine.max_layers == 1:
            node = design.nets[0].nodes
            lost = [("GND", node[0], node[1])]
            return done.model_copy(update={"complete": False, "unrouted": lost})
        return done

    worker = FakeWorker(f.replies())
    found = await build(f.SPEC_TEXT, f.MACHINE, worker, jobs=0, layers=1, layout_rounds=1,
                        toolkit=f.toolkit(route=route))  # fmt: skip
    said = [x for x in found[0].findings if x.rule == "author.one-layer"]
    assert len(said) == 1 and "one copper layer" in said[0].title
    assert "GND" in said[0].detail and "On two layers it could be laid out" in said[0].detail
    assert "The board does not meet" not in found[0].lost_because


async def test_a_circuit_that_works_on_one_layer_says_nothing():
    found = await build(f.SPEC_TEXT, f.MACHINE, FakeWorker(f.replies()), jobs=0, layers=1,
                        toolkit=f.toolkit())  # fmt: skip
    assert found[0].legal and not [x for x in found[0].findings if x.rule == "author.one-layer"]


def heavy_board(amps, *pads):
    refs = [p.ref for p in pads]
    plan = Plan(title="t", parts=[part(r, (0, 0)) for r in refs],
                nets={"GND": [(r, "1") for r in refs]}, currents={"GND": amps})  # fmt: skip
    parts = [Part(ref=r, value="", pins=[Pin(number="1", net="GND")]) for r in refs]
    board = Board(outline=[[(0, 0), (30, 0), (30, 14), (0, 14)]], pads=list(pads))
    design = Design(name="t", format="kicad", source="t", parts=parts, board=board, nets=[])
    machine = with_layers(FAB, 4)
    done, joined = add_planes(plan, design, machine, widths_for(plan, machine))
    return plan, set_planes(done), machine, joined


def terminal(ref, x):
    return Pad(ref=ref, number="1", net="GND", x=x, y=7, width=2.6, height=2.6, drill=1.3,
               layers=["*.Cu"])  # fmt: skip


@pytest.mark.parametrize(("amps", "solid"), [(0.3, False), (3.0, True)])
def test_a_plane_with_a_strong_current_joins_its_pads_without_spokes(amps, solid):
    plan, design, machine, joined = heavy_board(amps, terminal("J1", 5), terminal("J2", 25))
    assert joined == {"GND"}
    assert [z.solid for z in design.board.zones if z.net == "GND"] == [solid] * 2
    assert not thin_copper(plan, design, machine, Toolkit())


def test_spokes_of_an_inner_plane_do_not_carry_three_amps():
    plan, design, machine, _ = heavy_board(3.0, terminal("J1", 5), terminal("J2", 25))
    zones = [z.model_copy(update={"solid": False}) for z in design.board.zones]
    weak = design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})
    assert [f.rule for f in thin_copper(plan, weak, machine, Toolkit())] == ["author.thin-copper"]


def test_a_small_pad_reaches_its_plane_by_a_short_neck_or_not_at_all():
    pin = Pad(ref="U1", number="1", net="GND", x=15, y=7, width=0.3, height=1.4, layers=["F.Cu"])
    plan, design, machine, joined = heavy_board(2.0, terminal("J1", 4), pin)
    assert joined == {"GND"}
    assert not thin_copper(plan, design, machine, Toolkit())
    wall = [pin.model_copy(update={"ref": f"R{n}", "net": "A", "x": 15 + dx, "width": 2.2, "height": 5.6})
            for n, dx in enumerate((-1.5, 1.5))]  # fmt: skip
    _, design, _, joined = heavy_board(2.0, terminal("J1", 4), pin, *wall)
    assert not joined
