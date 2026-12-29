from freppy.machine import get_machine
from freppy.machine.shapes import board_shapes, close_pairs
from freppy.models import Board, Design, Net, Node, Pad, Part, Pin
from freppy.route import route

FAB = get_machine("jlcpcb-2layer")


def passage(own_gaps=None):
    """A narrow board with two large pads; the only way for net S leads between them."""

    def pad(ref, number, net, x, y, width, height):
        return Pad(ref=ref, number=number, net=net, x=x, y=y, width=width, height=height,
                   drill=0.5, layers=["*.Cu"])  # fmt: skip

    pads = [
        pad("U1", "1", "A", 1.35, 5, 2, 2), pad("U1", "2", "B", 3.85, 5, 2, 2),
        pad("J1", "1", "S", 2.6, 1.5, 1, 1), pad("J2", "1", "S", 2.6, 8.5, 1, 1),
    ]  # fmt: skip
    parts = [
        Part(ref=r, value="", pins=[Pin(number=p.number, net=p.net) for p in pads if p.ref == r])
        for r in ("U1", "J1", "J2")
    ]
    design = Design(
        name="t", format="kicad", source="t", parts=parts,
        nets=[Net(name="S", nodes=[Node(ref="J1", pin="1"), Node(ref="J2", pin="1")])],
        board=Board(outline=[[(0, 0), (5.2, 0), (5.2, 10), (0, 10)]], pads=pads),
    )  # fmt: skip
    return route(design, FAB, own_gaps=own_gaps)


def nearest(design):
    shapes = board_shapes(design)
    found = close_pairs(shapes, 1.0, lambda a, b: a.net != b.net and "track" in (a.kind, b.kind))
    return min(gap for _, _, gap in found)


def test_the_machine_decides_where_a_footprint_asks_for_nothing():
    done = passage()
    assert done.complete and FAB.min_gap <= nearest(done.design) < 0.2


def test_a_pad_that_asks_for_more_room_gets_it():
    done = passage({("U1", "1"): 0.2, ("U1", "2"): 0.2})
    assert not done.complete


def test_a_wish_below_the_limit_of_the_machine_changes_nothing():
    assert passage({("U1", "1"): 0.05}).complete


def test_a_narrow_piece_leads_into_a_near_pad_of_its_net_rather_than_out():
    """Pin 2 of a fine row sits beside a heat pad of its net, as sense pins of motor drivers do."""
    pads = [Pad(ref="U1", number=str(n + 1), net=net, x=5 + 0.65 * n, y=7, width=0.45, height=1.5,
                layers=["F.Cu"]) for n, net in enumerate(("A", "GND", "B"))]  # fmt: skip
    pads.append(Pad(ref="U1", number="9", net="GND", x=5.65, y=4.1, width=5, height=3.4, layers=["F.Cu"]))
    pins = [Pin(number=p.number, net=p.net) for p in pads]
    design = Design(
        name="t", format="kicad", source="t", parts=[Part(ref="U1", value="", pins=pins)],
        nets=[Net(name="GND", nodes=[Node(ref="U1", pin="2"), Node(ref="U1", pin="9")])],
        board=Board(outline=[[(0, 0), (12, 0), (12, 12), (0, 12)]], pads=pads),
    )  # fmt: skip
    done = route(design, FAB, widths={"GND": 0.52}, own_gaps={("U1", str(n)): 0.2 for n in (1, 2, 3)})
    assert done.complete and nearest(done.design) >= 0.2 - 1e-3
    assert max(max(t.y1, t.y2) for t in done.design.board.tracks) <= 7
