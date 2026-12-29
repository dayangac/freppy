from __future__ import annotations

import gzip

import pytest

from freppy.engine import Engine
from freppy.features.edit.desk import Desk, picture
from freppy.features.edit.ops import Flip, Move, Route
from freppy.features.edit.perform import Refused
from freppy.features.edit.session import Session
from freppy.features.source import Source
from freppy.models import Build, BuildConfig, Candidate, Via

from .boards import one_sided


def sides(session):
    board = session.state().board
    return {t.layer for t in board.tracks}, len(board.vias)


async def test_a_one_sided_build_opens_with_its_own_limits(tmp_path):
    design = one_sided().state().design
    engine = Engine(tmp_path)
    folder = engine.builds.dir / "20260101-000000-abcdef"
    (folder / "designs").mkdir(parents=True)
    best = Candidate(id="c1", legal=True, step="done")
    build = Build(id=folder.name, spec="ring", config=BuildConfig(machine="mill-1-64", layers=1),
                  status="passed", created=1, candidates=[best], best="c1")  # fmt: skip
    (folder / "run.json").write_text(build.model_dump_json())
    (folder / "candidates.json").write_text(f"[{best.model_dump_json()}]")
    (folder / "designs" / "c1.json.gz").write_bytes(gzip.compress(design.model_dump_json().encode()))
    sid, session = await Desk(engine).open(Source(build_id=build.id, candidate_id="c1"))
    assert session.ctx.machine.max_layers == 1
    assert session.verdict.finished and picture(sid, session)["one_sided"]


def test_a_move_lays_tracks_on_the_copper_side_and_keeps_the_wire_link():
    s = one_sided()
    assert s.verdict.finished
    link = [p for p in s.state().board.pads if p.ref == "W1"]
    s.do(Move(refs=["R3"], dx=-1, dy=1))
    s.do(Move(refs=["R4"], dx=1))
    assert s.verdict.finished and sides(s) == ({"F.Cu"}, 0)
    assert [p for p in s.state().board.pads if p.ref == "W1"] == link


def test_a_moved_wire_link_stays_joined():
    s = one_sided()
    s.do(Move(refs=["W1"], dy=-0.5))
    assert not s.verdict.missing and sides(s) == ({"F.Cu"}, 0)
    assert s.state().design.parts[-1].joined == [["1", "2"]]


def test_a_net_routed_again_stays_on_the_copper_side():
    s = one_sided()
    s.do(Route(net="B"))
    assert not s.verdict.missing and sides(s) == ({"F.Cu"}, 0)


def test_a_flip_is_refused_in_plain_words():
    s = one_sided()
    with pytest.raises(Refused, match="copper on one side only"):
        s.do(Flip(refs=["R1"]))
    assert s.at == 0


@pytest.mark.parametrize("what", ["via", "track"])
def test_copper_on_the_other_side_is_never_finished(what):
    first = one_sided()
    design = first.state().design.model_copy(deep=True)
    board = design.board
    if what == "via":
        board.vias.append(Via(x=14, y=11, size=1.8, drill=0.8, net="C", layers=["F.Cu", "B.Cu"]))
    else:
        t = next(t for t in board.tracks if t.net == "C")
        board.tracks.append(t.model_copy(update={"layer": "B.Cu"}))
    s = Session(design, first.ctx)
    assert not s.verdict.finished
    assert [f for f in s.verdict.errors if "one side only" in f.title]


def test_a_machine_without_an_edge_limit_is_held_to_the_one_kicad_uses():
    first = one_sided()
    design = first.state().design.model_copy(deep=True)
    design.board.tracks.append(
        design.board.tracks[0].model_copy(
            update={"x1": 10, "y1": 21.4, "x2": 12, "y2": 21.4, "width": 0.4, "net": None}
        )
    )
    s = Session(design, first.ctx)
    assert [f for f in s.verdict.errors if "edge" in f.title]
