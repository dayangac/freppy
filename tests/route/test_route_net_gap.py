import pytest
from route_boards import header, make, soic, two_pin

from freppy.checks.circuit import Circuit
from freppy.checks.spacing import levels, search_gaps, tight_places
from freppy.machine import get_machine
from freppy.route import route

FAB = get_machine("jlcpcb-2layer")


def design(high="+180V"):
    """Ground lies on both sides of the high net, whose straight ways lead past each other."""
    return make(
        {
            "J1": (header(2)[0], 4, 6), "J2": (header(2)[0], 30, 24), "R1": (two_pin()[0], 16, 12),
            "R2": (two_pin()[0], 20, 20), "U1": (soic(8)[0], 12, 22),
        },
        {high: ["J1.1", "R1.1", "R2.1"], "GND": ["J1.2", "J2.1", "R2.2", "U1.4"],
         "SIG": ["R1.2", "U1.1", "J2.2"], "B": ["U1.8", "U1.5"]},
        (36, 30),
    )  # fmt: skip


def tight(board):
    assert board.board.tracks
    return tight_places(board, levels_of(board))[0]


def levels_of(board):
    """Every other net counts as 0 V."""
    zero = [n.model_copy(update={"volts": None if n.name == "+180V" else 0}) for n in board.nets]
    return levels(Circuit(board.model_copy(update={"nets": zero}), {}))


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_net_that_asks_for_room_gets_it_from_every_other(seed):
    board = design()
    done = route(board, FAB, seed=seed, own_gaps=search_gaps(board))
    assert done.complete and not tight(done.design)


def test_without_the_wish_it_gets_no_more_than_the_others():
    assert all(tight(route(design(), FAB, seed=s).design) for s in range(3))


def test_a_wide_net_keeps_its_room_too():
    board = design()
    done = route(board, FAB, own_gaps=search_gaps(board), widths={"+180V": 0.8})
    tracks = [t for t in done.design.board.tracks if t.net == "+180V"]
    assert done.complete and not tight(done.design)
    assert max(t.width for t in tracks) >= 0.8


def test_no_room_is_said_and_the_net_is_still_routed():
    wall = {f"W{i}": [f"J3.{i}"] for i in range(1, 5)}
    board = make({"J1": (header(1)[0], 2, 5), "J2": (header(1)[0], 14, 5), "J3": (header(4)[0], 8, 5)},
                 {"+180V": ["J1.1", "J2.1"], **wall}, (16, 10))  # fmt: skip
    done = route(board, FAB, own_gaps={("", "+180V"): 1.25})
    assert done.complete and [f.rule for f in done.findings] == ["route.close"]


def test_a_net_without_a_wish_changes_nothing():
    board = design("+5V")
    assert search_gaps(board) == {}
    plain = route(board, FAB, seed=3)
    assert route(board, FAB, seed=3, own_gaps={}).design == plain.design
