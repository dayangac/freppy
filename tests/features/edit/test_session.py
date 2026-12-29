from __future__ import annotations

import shutil
from itertools import pairwise

import pytest

from freppy.features.edit.context import Context
from freppy.features.edit.ops import (
    AddHole,
    DropHole,
    Edge,
    Flip,
    Lock,
    Move,
    Rip,
    Route,
    Turn,
    Unlock,
)
from freppy.features.edit.perform import Refused
from freppy.features.edit.session import Session
from freppy.features.edit.state import apply
from freppy.machine import get_machine
from freppy.models import Outline, Track

from .boards import small_board, small_session

STEPS = [
    Route(), Move(refs=["R1"], dx=1.5, dy=0.5), Turn(refs=["R2"]), Flip(refs=["R3"]),
    Lock(refs=["R4"]), Rip(net="A"), AddHole(x=3, y=3, size="M2"), Move(refs=["H1"], dx=0.5),
    Route(net="A"), Unlock(refs=["R4"]), Turn(refs=["R1", "R4"], angle=45),
    Edge(outline=Outline(shape="rect", width=30, height=24)), DropHole(ref="H1"),
]  # fmt: skip


def text(session, at=None):
    return session.state(at).design.model_dump_json()


def test_undoing_everything_gives_the_first_board_back():
    s = small_session()
    first = text(s)
    for op in STEPS:
        s.do(op)
    last, end = text(s), s.at
    for _ in range(end):
        s.undo()
    assert text(s) == first
    for _ in range(end):
        s.redo()
    assert text(s) == last


def test_every_state_comes_back_from_its_journal_letter_by_letter():
    s = small_session()
    state = s.state()
    for op in STEPS:
        s.do(op)
        state = apply(state, s.entries[-1].change, s.ctx.yard)
        assert state.design.model_dump_json() == text(s), op.kind


def test_a_session_goes_on_after_a_restart(tmp_path):
    s = small_session(tmp_path / "one")
    s.begin({})
    for op in STEPS:
        s.do(op)
    s.undo()
    again = small_session(tmp_path / "one")
    again.resume()
    assert again.at == s.at and len(again.entries) == len(s.entries)
    assert text(again) == text(s)


def test_a_damaged_last_line_loses_only_that_step(tmp_path):
    s = small_session(tmp_path / "one")
    s.begin({})
    s.do(Route())
    s.do(Move(refs=["R1"], dx=1))
    with (s.folder / "journal.jsonl").open("a") as f:
        f.write('{"op": {"kind": "mo\n')
    again = small_session(tmp_path / "one")
    again.resume()
    assert text(again) == text(s)


def test_a_move_keeps_every_other_track():
    s = small_session()
    s.do(Route())
    assert s.verdict.finished
    before = {t.net: [x for x in s.state().board.tracks if x.net == t.net] for t in s.state().board.tracks}
    s.do(Move(refs=["R1"], dx=1, dy=0))
    after = s.state().board.tracks
    assert s.verdict.finished
    for net in "CD":
        assert [t for t in after if t.net == net] == before[net]


def test_a_locked_part_does_not_move():
    s = small_session()
    s.do(Lock(refs=["R1"]))
    with pytest.raises(Refused, match="R1 is locked"):
        s.do(Move(refs=["R1", "R2"], dx=1))


def test_a_deleted_net_stays_open_until_it_is_routed():
    s = small_session()
    s.do(Route())
    s.do(Rip(net="A"))
    s.do(Move(refs=["R1"], dx=1))
    assert not [t for t in s.state().board.tracks if t.net == "A"]
    assert not s.verdict.finished
    s.do(Route(net="A"))
    assert s.verdict.finished


def test_parts_on_each_other_are_never_finished():
    s = small_session()
    s.do(Move(refs=["R1"], dx=11, dy=0))
    assert "edit.overlap" in {f.rule for f in s.verdict.errors}


def test_trying_a_move_changes_nothing():
    s = small_session()
    s.do(Route())
    before = text(s)
    found = s.attempt(Move(refs=["R1"], dx=11, dy=0))
    assert found["findings"]
    assert text(s) == before


def test_two_open_links_between_pads_of_one_name_are_both_listed():
    design = small_board()
    shell = [
        design.board.pads[0].model_copy(update={"ref": "J1", "number": "S", "x": x, "y": 11})
        for x in (3, 13, 25)
    ]
    design.board.pads += shell
    design.parts.append(design.parts[0].model_copy(update={"ref": "J1"}))
    s = Session(design, Context(get_machine("jlcpcb-2layer"), "build"))
    listed = [f for f in s.verdict.findings if f.rule == "edit.open"]
    assert len(listed) == len(s.verdict.missing)


def test_a_folder_that_was_removed_is_written_again(tmp_path):
    s = small_session(tmp_path / "one")
    s.begin({"source": {}})
    s.do(Route())
    shutil.rmtree(s.folder)
    s.do(Move(refs=["R1"], dx=1))
    assert (s.folder / "about.json").exists() and (s.folder / "base.json.gz").exists()
    again = small_session(tmp_path / "one")
    again.resume()
    assert text(again) == text(s)


@pytest.mark.parametrize("over, open_nets", [(0.0, ["B"]), (0.05, [])])
def test_copper_that_only_touches_a_pad_does_not_join_it(over, open_nets):
    design = small_board()
    # From the right pad of R1 along the upper side of the left pad of R2.
    side = 5.3 - 0.125 + over
    design.board.tracks = [
        Track(x1=8.95, y1=6, x2=8.95, y2=side, width=0.25, layer="F.Cu", net="B"),
        Track(x1=8.95, y1=side, x2=19.05, y2=side, width=0.25, layer="F.Cu", net="B"),
    ]
    s = Session(design, Context(get_machine("jlcpcb-2layer"), "build"))
    assert [m[0] for m in s.verdict.missing if m[0] == "B"] == open_nets
    s.do(Route())
    assert s.verdict.finished


@pytest.mark.parametrize("short, bad", [(0.0, 0), (0.00018, 1), (0.01, 1)])
def test_kicad_lets_nothing_pass_at_the_board_edge(short, bad):
    design = small_board()
    machine = get_machine("jlcpcb-2layer")
    y = 22 - machine.edge_clearance - 0.2 + short
    design.board.tracks = [Track(x1=10, y1=y, x2=12, y2=y, width=0.4, layer="F.Cu", net="A")]
    s = Session(design, Context(machine, "build"))
    assert len([f for f in s.verdict.errors if "board edge" in f.title]) == bad


def test_a_track_a_hair_past_the_limit_is_laid_again_when_the_edge_moves():
    design = small_board()
    corners = [(8.95, 16), (8.95, 19), (19.05, 19), (19.05, 16)]
    design.board.tracks = [
        Track(x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.25, layer="F.Cu", net="D")
        for a, b in pairwise(corners)
    ]
    s = Session(design, Context(get_machine("jlcpcb-2layer"), "build"))
    s.do(Edge(outline=Outline(shape="rect", width=28, height=19.125 + s.ctx.edge - 0.0002)))
    assert not [f for f in s.verdict.errors if "board edge" in f.title]
    assert not [m for m in s.verdict.missing if m[0] == "D"]
