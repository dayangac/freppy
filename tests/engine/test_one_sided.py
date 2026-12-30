import pytest
from build_helpers import candidate

from freppy.engine import Engine
from freppy.engine.builds import _copper_layers
from freppy.models import Board, Pad, Track


def board(*, back=False, lead=False):
    made = candidate("c1")
    b = made.design.board
    b.layers = ["F.Cu", "B.Cu"]
    b.vias, b.zones = [], []
    b.tracks = [Track(net="A", x1=1, y1=1, x2=4, y2=1, width=0.5, layer="F.Cu")]
    if back:
        b.tracks.append(Track(net="A", x1=1, y1=1, x2=4, y2=1, width=0.5, layer="B.Cu"))
    if lead:
        b.pads.append(Pad(ref="J1", number="1", net="A", x=1, y=1, width=2, height=2, drill=0.9,
                          layers=["F.Cu", "B.Cu"]))  # fmt: skip
    return made


@pytest.mark.parametrize("lead", [False, True])
def test_a_one_sided_mill_can_judge_its_own_board(tmp_path, lead):
    builds = Engine(tmp_path).builds
    mill = builds.modules.get_machine("mill-1-64")
    assert mill.max_layers == 1
    assert builds._as_built(mill, board(lead=lead)) == mill


def test_copper_on_the_back_is_too_much_for_it(tmp_path):
    builds = Engine(tmp_path).builds
    mill = builds.modules.get_machine("mill-1-64")
    with pytest.raises(ValueError, match="2 copper layers"):
        builds._as_built(mill, board(back=True))


def test_a_board_with_tracks_on_the_back_only_has_one_layer():
    hole = Pad(
        ref="J1", number="1", net="A", x=1, y=1, width=1.7, height=1.7, shape="circle",
        layers=["F.Cu", "B.Cu"], drill=1,
    )  # fmt: skip
    back = Track(x1=1, y1=1, x2=9, y2=1, width=0.4, layer="B.Cu", net="A")
    board = Board(layers=["F.Cu", "B.Cu"], pads=[hole], tracks=[back])
    assert _copper_layers(board) == 1
    board.tracks.append(back.model_copy(update={"layer": "F.Cu"}))
    assert _copper_layers(board) == 2
