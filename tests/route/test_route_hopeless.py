import itertools
import math
import random

import pytest
from route_boards import B, F, generated, header, make, soic, tqfp32, two_pin

from freppy.machine import check_machine, get_machine
from freppy.machine.shapes import board_shapes, bores
from freppy.models import Severity, Track
from freppy.route import route, router, search, unrouted
from freppy.route.negotiate import Negotiator

FAB = get_machine("generic-fab")
MILL = get_machine("mill-1-64")
R = two_pin()[0]


@pytest.fixture
def steps(monkeypatch):
    made = []

    class Counted(search.Budget):
        def __init__(self, *args):
            super().__init__(*args)
            made.append(self)

    monkeypatch.setattr(router, "Budget", Counted)
    return lambda: made[-1].used


def crossing(count):
    """Two rows wired in opposite order: on one layer most of these nets must cross."""
    placed = {"J1": (header(count)[0], 3, 10), "J2": (header(count)[0], 17, 10)}
    nets = {f"N{i}": [f"J1.{i}", f"J2.{count + 1 - i}"] for i in range(1, count + 1)}
    return make(placed, nets, (20, 20))


def rules_of(result):
    return {f.rule for f in result.findings}


def test_a_walled_in_pad_is_proven_hopeless(steps):
    design = make({"R1": (R, 5, 5), "R2": (R, 12, 5)}, {"A": ["R1.2", "R2.1"]}, (20, 10))
    ring = [(3, 3), (8, 3), (8, 7), (3, 7), (3, 3)]
    design.board.tracks = [
        Track(net="WALL", x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.3, layer=layer)
        for layer in (F, B)
        for a, b in itertools.pairwise(ring)
    ]
    result = route(design, FAB)
    found = [f for f in result.findings if f.rule == "route.hopeless"]
    assert not result.complete and len(found) == 1
    assert found[0].locations[0].net == "A" and "R1.2" in found[0].title
    assert steps() < 100_000


def test_pads_the_machine_cannot_isolate_are_proven_hopeless(steps):
    shape = tqfp32()[0]
    nets = {f"N{i}": [f"U1.{i}", f"U2.{33 - i}"] for i in range(1, 25)}
    design = make({"U1": (shape, 10, 10), "U2": (shape, 30, 10)}, nets, (40, 20), layers=(F,))
    result = route(design, MILL)
    found = [f for f in result.findings if f.rule == "route.hopeless"]
    assert len(found) == 1 and "gap is 0.3 mm" in found[0].detail
    assert steps() <= router.WORK / 4 + 5000


@pytest.mark.parametrize(
    ("machine", "count", "seed"),
    [(FAB, 10, 0), (FAB, 20, 1), (MILL, 3, 0), (MILL, 5, 1), (MILL, 5, 2)],
    ids=lambda v: getattr(v, "name", v),
)
def test_a_board_that_routes_is_never_called_hopeless(machine, count, seed):
    design = generated(count, seed)
    assert route(design, machine).complete
    stack = [F, B]
    layers = router._routing_layers(design, machine, stack)
    shapes = board_shapes(design) + bores(design)
    for step in (0.1, 0.2, 0.4):
        plan = Negotiator(
            design.board, shapes, stack, layers, router._rules(machine)[-1], step,
            random.Random(0), search.Budget(10**7, math.inf),
        )  # fmt: skip
        assert plan.walled_in([job.name for job in plan.jobs]) == []


def test_wire_links_are_offered_but_not_added():
    result = route(crossing(4), MILL)
    assert not result.complete and result.unrouted
    offer = [f for f in result.findings if f.rule == "route.jumpers"]
    assert len(offer) == 1 and offer[0].severity == Severity.info
    ends = offer[0].locations
    assert len(ends) == 2 * len(result.unrouted)
    assert f"{len(ends) // 2} wire link" in offer[0].title
    assert {p.ref for p in result.design.parts} == {"J1", "J2"}


def test_wire_links_complete_the_board_when_asked():
    design = crossing(4)
    result = route(design, MILL, jumpers=True)
    assert result.complete, (result.unrouted, rules_of(result))
    wires = [p for p in result.design.parts if p.ref.startswith("W")]
    assert wires and all(p.joined == [["1", "2"]] for p in wires)
    assert unrouted(result.design) == [] and check_machine(result.design, MILL) == []
    assert "route.jumpers" in rules_of(result)
    assert {t.layer for t in result.design.board.tracks} == {B}
    pads = [p for p in result.design.board.pads if p.ref.startswith("W")]
    assert len(pads) == 2 * len(wires) and all(p.drill >= MILL.min_drill for p in pads)
    # Without the wires the board falls apart again.
    for p in wires:
        p.joined = []
    assert len(unrouted(result.design)) >= len(wires)


def test_wire_links_are_not_offered_where_they_are_not_needed():
    assert "route.jumpers" not in rules_of(route(generated(3), MILL, jumpers=True))
    assert "route.jumpers" not in rules_of(route(crossing(4), FAB))


def test_twelve_parts_on_one_layer_need_a_few_links():
    result = route(generated(12, 40), MILL, seed=40, jumpers=True)
    assert result.complete, result.unrouted
    links = [p for p in result.design.parts if p.value == "wire link"]
    (note,) = [f for f in result.findings if f.rule == "route.jumpers"]
    assert 0 < len(links) <= 10 and note.title.startswith(f"{len(links)} wire link")


def test_surface_parts_get_wire_links_too():
    shape = soic(8)[0]
    nets = {f"N{i}": [f"U1.{i}", f"U2.{i}"] for i in range(1, 9)}
    design = make({"U1": (shape, 8, 10), "U2": (shape, 24, 10)}, nets, (32, 20))
    result = route(design, MILL, jumpers=True)
    assert result.complete, (result.unrouted, rules_of(result))
    assert check_machine(result.design, MILL) == []


def test_every_wire_end_has_a_hole_of_its_own():
    # Three walls leave the pads of one net in four rooms, so three wires must meet.
    placed = {f"J{i}": ([("1", 0, 0, 2, 2, 1.0)], 5 + 10 * i, 10) for i in range(4)}
    design = make(placed, {"A": [f"J{i}.1" for i in range(4)]}, (40, 20))
    design.board.tracks = [
        Track(net=f"X{i}", x1=x, y1=0.8, x2=x, y2=19.2, width=0.4, layer=layer)
        for i, x in enumerate((10, 20, 30))
        for layer in (F, B)
    ]
    result = route(design, MILL, jumpers=True)
    assert result.complete, (result.unrouted, rules_of(result))
    holes = [(p.x, p.y) for p in result.design.board.pads if p.ref.startswith("W")]
    assert len(holes) == 6
    assert min(math.dist(a, b) for a, b in itertools.combinations(holes, 2)) >= 1.6 + 0.4 - 1e-6


def test_no_wire_link_ends_under_a_part():
    design = crossing(4)
    first = route(design, MILL, jumpers=True).design
    x, y = next((p.x, p.y) for p in first.board.pads if p.ref.startswith("W"))
    x0, y0, x1, y1 = box = (x - 0.6, y - 0.6, x + 0.6, y + 0.6)
    result = route(design, MILL, jumpers=True, bodies=[box])
    assert result.complete
    for p in result.design.board.pads:
        if p.ref.startswith("W"):
            r = p.width / 2 - 1e-6
            assert p.x + r <= x0 or p.x - r >= x1 or p.y + r <= y0 or p.y - r >= y1
