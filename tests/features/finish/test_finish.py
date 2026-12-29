from __future__ import annotations

import math
import re
from pathlib import Path

import pytest
from finish_boards import half_done, needs_kicad, shut_in

from freppy.features.finish.board import drc, open_board
from freppy.features.finish.keep import Changed, compare, new_items
from freppy.features.finish.model import Options
from freppy.features.finish.raw import read_raw
from freppy.features.finish.routes import crowded, loose_pieces, open_links, route_rest
from freppy.features.finish.rules import read_rules
from freppy.features.finish.run import finish, look
from freppy.features.finish.texts import tidy
from freppy.features.finish.vias import stitch
from freppy.features.finish.why import explain_all


def far(track, x, y):
    dx, dy = track.x2 - track.x1, track.y2 - track.y1
    t = min(max(((x - track.x1) * dx + (y - track.y1) * dy) / ((dx * dx + dy * dy) or 1), 0), 1)
    return math.dist((x, y), (track.x1 + t * dx, track.y1 + t * dy))


# The proof that nothing else changed


def test_only_new_copper_passes_the_comparison(tmp_path):
    old = half_done()
    text = old.text()
    old.track("B", (7, 9), (19, 14))
    kept = compare(text, old.text())
    assert (kept.tracks, kept.vias, kept.texts) == (1, 0, [])
    assert [kind for kind, _ in new_items(text, old.text()).values()] == ["track"]


@pytest.mark.parametrize(
    ("was", "now"),
    [
        ("(start 7 6) (end 7 9)", "(start 7 6) (end 7 9.01)"),
        ("(at 20 6)", "(at 20 6.1)"),
        ("(at 0 -2 0)", "(at 0 -2.5 0)"),
        ("(segment (start 7 6)", "(gr_arc (start 7 6)"),
        ("(paper \"A4\")", "(paper \"A3\")"),
    ],
)
def test_any_other_change_is_caught(was, now):
    text = half_done().text()
    assert was in text
    with pytest.raises(Changed):
        compare(text, text.replace(was, now, 1))


def test_a_moved_reference_text_passes_only_when_texts_were_asked_for():
    text = half_done().text()
    moved = text.replace("(at 0 -2 0)", "(at 0 2.5 90)", 1)
    assert len(compare(text, moved, texts=True).texts) == 1
    with pytest.raises(Changed):
        compare(text, text.replace("(size 1 1) (thickness 0.15)", "(size 2 2) (thickness 0.15)", 1), texts=True)


# The board's own rules


def test_net_classes_and_patterns_give_the_rules_of_a_net(tmp_path):
    high = {"name": "HV", "clearance": 1.0, "track_width": 0.5}
    rules = read_rules(half_done().save(tmp_path, classes=[high], patterns=[("HV", "B*")]))
    assert (rules.of("B").clearance, rules.of("B").width) == (1.0, 0.5)
    assert rules.of("A").clearance == 0.2
    assert rules.gap("A", "B") == 1.0


def test_a_broken_project_file_does_not_stop_the_reading(tmp_path):
    board = half_done().save(tmp_path)
    board.with_suffix(".kicad_pro").write_text('{"net_settings": {"classes": [7, {"clearance": "x"}]}}')
    assert read_rules(board).of("A").clearance > 0


# Routes


def test_the_rest_is_routed_and_what_was_there_stays(tmp_path):
    board = half_done().save(tmp_path)
    design = open_board(board)
    assert {n for n, *_ in open_links(design)} >= {"B"}
    done = route_rest(design, read_rules(board), ["B"], seconds=30)
    assert open_links(done.design, ["B"]) == []
    count = len(design.board.tracks)
    assert done.design.board.tracks[:count] == design.board.tracks
    assert {t.net for t in done.tracks} == {"B"}


def test_a_class_with_a_large_clearance_keeps_its_distance(tmp_path):
    high = {"name": "HV", "clearance": 1.0, "track_width": 0.25}
    board = half_done().save(tmp_path, classes=[high], patterns=[("HV", "A")])
    design, rules = open_board(board), read_rules(board)
    done = route_rest(design, rules, ["B"], seconds=30)
    assert done.tracks
    assert not crowded(done.design, rules, len(design.board.tracks), len(design.board.vias))


def test_a_loose_piece_counts_as_open(tmp_path):
    page = half_done()
    page.track("B", (12, 12), (14, 12))
    design = open_board(page.save(tmp_path))
    assert [x.net for x in loose_pieces(design, ["B"])] == ["B"]


def test_a_shut_in_pad_is_explained_with_a_way_out(tmp_path):
    board = shut_in().save(tmp_path)
    design, rules = open_board(board), read_rules(board)
    done = route_rest(design, rules, ["B"], seconds=5)
    left = open_links(done.design, ["B"])
    assert len(left) == 1
    [why] = explain_all(done.design, rules, left, 5)
    assert why.link.net == "B"
    assert "A" in why.nets
    assert why.ways


# Ground vias


def ground(tmp_path, page, **options):
    board = page.save(tmp_path)
    design = open_board(board)
    found = stitch(design, read_raw(board.read_text()), read_rules(board), Options(**options))
    return design, found


@needs_kicad
def test_ground_vias_keep_off_nets_parts_and_keepouts(tmp_path):
    page = half_done()
    page.part("U1", 11, 13, [("1", "GND", 0, 0, 0.8, 0.8)], yard=(2, 2))
    page.zone(None, "F.Cu", ((24, 2), (28, 18)),
              "(keepout (tracks allowed) (vias not_allowed) (pads allowed) (copperpour allowed) "
              "(footprints allowed))")  # fmt: skip
    report = finish(page.save(tmp_path / "in"), tmp_path / "work",
                    Options(routes=False, texts=False, spacing=4))  # fmt: skip
    assert len(report.ground_vias) >= 4
    assert {v.net for v in report.ground_vias} == {"GND"}
    design = open_board(tmp_path / "in" / "half.kicad_pcb")
    for v in report.ground_vias:
        assert not (24 - 0.3 < v.x < 28.3 and 2 - 0.3 < v.y < 18.3)
        assert not (abs(v.x - 11) < 2.3 and abs(v.y - 13) < 2.3)
        others = [t for t in design.board.tracks if t.net != "GND"]
        assert min(far(t, v.x, v.y) for t in others) >= 0.3 + 0.2 + 0.125 - 1e-6
    assert report.judged.new == []


def test_no_ground_area_means_no_vias_and_says_so(tmp_path):
    _, found = ground(tmp_path, shut_in())
    assert found.vias == []
    assert found.notes


# Reference texts


def test_only_faulty_texts_move(tmp_path):
    page = half_done()
    page.part("R9", 12, 14, [("1", "A", 0, 0, 1.5, 1.5)], text=(0, 0, 180))
    board = page.save(tmp_path)
    text, moved = tidy(open_board(board))
    assert [t.ref for t in moved] == ["R9"]
    x, y, angle = moved[0].after
    assert angle in (0, 90)
    assert max(abs(x - 12), abs(y - 14)) > 1
    assert len(compare(board.read_text(), text, texts=True).texts) == 1


def test_tidying_twice_changes_nothing_more(tmp_path):
    page = half_done()
    page.part("R9", 12, 14, [("1", "A", 0, 0, 1.5, 1.5)], text=(0, 0, 0))
    first, moved = tidy(open_board(page.save(tmp_path / "a")))
    assert moved
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "half.kicad_pcb").write_text(first)
    again, moved = tidy(open_board(tmp_path / "b" / "half.kicad_pcb"))
    assert (again, moved) == (first, [])


# All together, with KiCad as the judge


@needs_kicad
def test_a_board_is_finished_on_a_copy(tmp_path):
    board = half_done().save(tmp_path / "in")
    before = board.read_bytes()
    report = finish(board, tmp_path / "work", Options(spacing=4))
    assert board.read_bytes() == before
    assert report.open and not report.left
    assert report.judged.open_after == 0 and report.judged.agrees
    assert report.judged.new == []
    assert drc(tmp_path / "work" / "0-start" / board.name).open
    result = Path(report.file).read_text()
    for own in re.findall(r'\(segment .*?\)\)', before.decode()):
        assert own in result


@needs_kicad
def test_the_open_links_are_listed_before_the_start(tmp_path):
    report = look(half_done().save(tmp_path / "in"), tmp_path / "look")
    assert [(o.net, {o.a.ref, o.b.ref}) for o in report.open] == [("B", {"R1", "R3"})]


@needs_kicad
def test_an_unknown_net_is_refused(tmp_path):
    with pytest.raises(ValueError, match="NOPE"):
        finish(half_done().save(tmp_path / "in"), tmp_path / "w", Options(nets=["NOPE"]))
