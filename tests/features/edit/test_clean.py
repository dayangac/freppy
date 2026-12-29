from __future__ import annotations

import pytest

from freppy.features.edit.clean import rated, tidy
from freppy.features.edit.ops import Lock, Move, Route
from freppy.features.edit.perform import Refused, areas_of
from freppy.features.edit.wiring import stitches

from .boards import poured_session, small_session


def spread(session):
    """Moves two parts away from their partners, so that there is something to improve."""
    session.do(Route())
    session.do(Move(refs=["R1"], dx=-3, dy=-2))
    session.do(Move(refs=["R3"], dx=3, dy=3))
    return session


def test_clean_up_finds_a_better_board_and_leaves_locked_parts():
    s = spread(small_session())
    s.do(Lock(refs=["R1", "R2"]))
    before = s.state()
    found = tidy(before, s.ctx, s.wishes, seconds=4)
    after = found.done.state
    assert found.verdict.finished and found.score > rated(before, s.ctx)[0]
    for ref in ("R1", "R2"):
        assert after.place(ref) == before.place(ref)
    locked_net = [t for t in before.board.tracks if t.net == "B"]
    assert [t for t in after.board.tracks if t.net == "B"] == locked_net


def test_clean_up_with_nothing_free_is_refused():
    s = small_session()
    s.do(Lock(refs=["R1", "R2", "R3", "R4"]))
    with pytest.raises(Refused):
        tidy(s.state(), s.ctx, s.wishes)


def test_clean_up_keeps_the_ground_area_and_gains_nothing_from_its_vias():
    s = poured_session()
    s.do(Move(refs=["R1"], dx=-3, dy=-2))
    state = s.state()
    assert areas_of(state)
    lone = stitches(state.design, {"GND"})
    bare = state.with_board(vias=[v for i, v in enumerate(state.board.vias) if i not in lone])
    assert rated(state, s.ctx)[0] == rated(bare, s.ctx)[0]
    if found := tidy(state, s.ctx, s.wishes, seconds=4):
        assert areas_of(found.done.state) >= areas_of(state)


def test_clean_up_takes_parts_off_each_other_and_back_on_the_board():
    s = small_session()
    s.do(Route())
    s.do(Move(refs=["R1"], dx=11))
    s.do(Move(refs=["R3"], dx=8.5))
    assert not s.verdict.finished
    found = tidy(s.state(), s.ctx, s.wishes)
    assert found and found.verdict.finished
