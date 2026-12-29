from __future__ import annotations

from freppy.features.edit import session
from freppy.features.edit.ops import Lock, Move, Route
from freppy.features.edit.session import Session
from freppy.models import Finding, Location, Severity

from .boards import poured_session


def text(session, at=None):
    return session.state(at).design.model_dump_json()


def filled(design, mark=1.0, loop=None):
    """Stands in for KiCad: a fill over the whole board, with a mark to tell it apart."""
    loop = loop or [(mark, 1.0), (27.0, 1.0), (27.0, 21.0), (mark, 21.0)]
    zones = [
        z.model_copy(update={"filled": {n: [loop] for n in z.layers}}) for z in design.board.zones
    ]
    return design.model_copy(update={"board": design.board.model_copy(update={"zones": zones})})


def kicad(mark=1.0, *errors):
    """The answer of a refill: the filled board and what KiCad's DRC found on it."""
    return lambda design: (filled(design, mark), list(errors))


def island(*errors):
    """A refill whose copper stays clear of every pad and track."""
    loop = [(13.5, 10.5), (14.5, 10.5), (14.5, 11.5), (13.5, 11.5)]
    return lambda design: (filled(design, loop=loop), list(errors))


STARVED = Finding(
    id="k1", rule="drc_starved_thermal", severity=Severity.error,
    title="Thermal relief incomplete", detail="",
    locations=[Location(ref="R1", pin="1", net="GND")],
)  # fmt: skip


def users_board(folder=None) -> Session:
    """A board as it comes from a KiCad file, with saved fills."""
    s = poured_session()
    return Session(filled(s.state().design), s.ctx, folder)


def test_a_board_with_old_fills_is_not_finished_until_they_are_new():
    s = users_board()
    s.do(Move(refs=["R3"], dx=0.5))
    assert s.verdict.stale and not s.verdict.finished
    assert s.refill(kicad(2.0))
    assert not s.verdict.stale
    assert s.state().board.zones[0].filled["F.Cu"][0][0][0] == 2.0


def test_an_old_fill_touches_nothing():
    s = users_board()
    s.do(Move(refs=["R3"], dx=0.5))
    assert not [f for f in s.verdict.errors if f.rule == "machine.gap"]


def test_locking_a_part_leaves_the_fills_valid():
    s = users_board()
    s.do(Lock(refs=["R1"]))
    assert not s.verdict.stale


def test_a_refill_after_undo_keeps_the_steps_to_redo():
    s = users_board()
    first = text(s)
    s.do(Move(refs=["R3"], dx=0.5))
    s.do(Lock(refs=["R1"]))
    s.do(Route(net="B"))
    tracks = s.state().board.tracks
    s.undo()
    s.undo()
    s.refill(kicad(3.0))
    assert not s.verdict.stale and len(s.entries) == 3
    s.redo()
    s.redo()
    assert s.verdict.stale and s.state().board.tracks == tracks
    for _ in range(3):
        s.undo()
    assert text(s) == first


def test_a_fill_that_comes_too_late_is_thrown_away():
    s = users_board()
    s.do(Move(refs=["R3"], dx=0.5))

    def slow(design):
        s.do(Move(refs=["R3"], dy=0.5))
        return filled(design), []

    assert not s.refill(slow)
    assert s.verdict.stale and s.at == 2


def test_a_refill_outlives_a_restart(tmp_path):
    s = users_board(tmp_path / "one")
    s.begin({})
    s.do(Move(refs=["R3"], dx=0.5))
    s.refill(kicad(2.0))
    again = users_board(tmp_path / "one")
    again.resume()
    assert text(again) == text(s) and not again.verdict.stale


def test_the_fast_verdict_never_calls_a_board_finished_before_the_slow_checks():
    s = poured_session()
    s.do(Move(refs=["R3"], dx=0.5))
    assert not s.quick.whole and not s.quick.finished
    s.settle()
    assert s.quick.whole and s.quick.finished == s.verdict.finished


def test_slow_checks_of_an_older_board_are_not_kept(monkeypatch):
    s = poured_session()
    s.do(Move(refs=["R3"], dx=0.5))
    real = session.judge

    def overtaken(*args, **more):
        monkeypatch.setattr(session, "judge", real)
        s.do(Move(refs=["R3"], dy=0.5))
        return real(*args, **more)

    monkeypatch.setattr(session, "judge", overtaken)
    s.settle()
    assert not s.quick.whole


def test_what_kicad_finds_after_the_fill_keeps_a_board_from_being_finished(tmp_path):
    s = users_board(tmp_path / "one")
    s.begin({})
    s.do(Move(refs=["R3"], dx=0.5))
    s.refill(island(STARVED))
    assert not s.verdict.stale and not s.verdict.finished
    assert "Thermal relief incomplete" in [f.title for f in s.verdict.errors]
    again = users_board(tmp_path / "one")
    again.resume()
    assert not again.verdict.finished
    s.do(Lock(refs=["R1"]))
    assert not s.verdict.finished
    s.do(Move(refs=["R3"], dx=-0.5))
    s.refill(island())
    assert s.verdict.finished
    s.go(1)
    assert not s.verdict.finished


def test_an_error_of_our_own_on_the_same_part_does_not_hide_what_kicad_found():
    s = users_board()
    s.do(Move(refs=["R3"], dx=0.5))
    s.refill(kicad(2.0, STARVED))
    assert [f for f in s.verdict.errors if "R1" in f.title and "touches zone" in f.title]
    assert "Thermal relief incomplete" in [f.title for f in s.verdict.errors]
