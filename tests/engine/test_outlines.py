import math

import pytest

from freppy.engine.outlines import measured, parse_outline, reshape, smaller
from freppy.models import Board, Design, Outline


def board(*ring):
    return Design(name="b", format="kicad", source="", parts=[], nets=[], board=Board(outline=[list(ring)]))  # fmt: skip


RECT = Outline(shape="rect", width=40, height=30, corner=2)
CIRCLE = Outline(shape="circle", width=40)
FIT = Outline(corner=3)
EDGE = Outline(shape="rect", width=30, height=20)


def test_measured():
    assert measured(board((5, 5), (45, 5), (45, 35), (5, 35))) == RECT.model_copy(update={"corner": 1})
    ring = [(20 * math.cos(a / 32 * math.pi), 20 * math.sin(a / 32 * math.pi)) for a in range(64)]
    assert measured(board(*ring)) == CIRCLE
    corner = [(0, 0), (10, 0), (10, 5), (5, 5), (5, 10), (0, 10)]
    assert measured(board(*corner)).points == corner
    assert measured(board()) is None


@pytest.mark.parametrize(
    ("asked", "change", "result"),
    [
        (RECT, {}, None),
        (RECT, {"corner": 3}, RECT.model_copy(update={"corner": 3})),
        (None, {"corner": 3}, EDGE.model_copy(update={"corner": 3})),
        (FIT, {"margin": 2}, Outline(corner=3, margin=2)),
        (RECT, {"shape": "circle"}, Outline(shape="circle", width=50, corner=2)),
        (FIT, {"shape": "circle"}, Outline(shape="circle", width=37, corner=3)),
        (RECT, {"shape": "circle", "width": 45}, Outline(shape="circle", width=45, corner=2)),
        (RECT, {"width": 20}, Outline(shape="rect", width=20, height=30, corner=2)),
        (FIT, {"width": 20}, Outline(shape="rect", width=20, height=20, corner=3)),
        (CIRCLE, {"width": 20}, Outline(shape="circle", width=20)),
        (RECT, {"shape": "fit"}, Outline(corner=2)),
    ],
)
def test_reshape(asked, change, result):
    assert reshape(asked, EDGE, **change) == result


def test_smaller():
    assert smaller(RECT, EDGE, fitted=False) == Outline(corner=2)
    assert smaller(None, EDGE, fitted=False) == Outline()
    assert smaller(FIT, EDGE, fitted=False) == Outline(shape="rect", width=24, height=16, corner=3)
    assert smaller(RECT, EDGE, fitted=True) == Outline(shape="rect", width=32, height=24, corner=2)
    assert smaller(CIRCLE, None, fitted=False).width == 32
    with pytest.raises(ValueError, match="no finished board"):
        smaller(FIT, None, fitted=False)


def test_parse_outline(tmp_path):
    assert parse_outline("fit") == {"shape": "fit"}
    assert parse_outline("40x30.5") == {"shape": "rect", "width": 40, "height": 30.5}
    assert parse_outline("circle:40") == {"shape": "circle", "width": 40}
    corners = [(0, 0), (10, 0), (5, 8.5)]
    for text in ("[[0,0],[10,0],[5,8.5]]", "# corners\n0 0\n10, 0\n\n5;8.5\n0 0\n"):
        (tmp_path / "p").write_text(text)
        assert parse_outline(str(tmp_path / "p")) == {"shape": "polygon", "points": corners}
    for text in ("0 0\n1 x", "0 0 0", "nan 1\n1 1\n2 2"):
        (tmp_path / "p").write_text(text)
        with pytest.raises(ValueError):
            parse_outline(str(tmp_path / "p"))
    with pytest.raises(ValueError):
        parse_outline("round")
