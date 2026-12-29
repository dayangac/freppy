from __future__ import annotations

import math
import re
from pathlib import Path

import pytest
from finish_boards import KEEP_VIAS, Page, fine_package, half_done, needs_kicad, shut_in

from freppy.features.finish.board import drc, open_board, put
from freppy.features.finish.keep import Changed, compare, new_items
from freppy.features.finish.model import Options
from freppy.features.finish.raw import read_raw
from freppy.features.finish.routes import crowded, loose_pieces, open_links, route_rest
from freppy.features.finish.rules import read_rules
from freppy.features.finish.run import finish, look
from freppy.features.finish.texts import tidy
from freppy.features.finish.vias import stitch
from freppy.features.finish.why import explain_all
from freppy.models import Track, Via

FINE = [{"name": "Fine", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}]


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


@pytest.mark.parametrize(
    ("vias", "bad"),
    [
        ([(12, 12)], set()),
        ([(12, 12), (12.45, 12)], {"B"}),  # holes 0.15 mm apart, one net
        ([(0.5, 10)], {"B"}),  # too near to the edge
        ([(26, 10)], {"B"}),  # in an area without vias
    ],
)
def test_new_copper_is_held_against_every_rule(tmp_path, vias, bad):
    page = half_done()
    page.zone(None, "F.Cu", ((24, 8), (28, 12)), KEEP_VIAS)
    board = page.save(tmp_path)
    design = open_board(board)
    old = len(design.board.tracks), len(design.board.vias)
    new = [Via(net="B", x=x, y=y, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]) for x, y in vias]
    trial = design.model_copy(update={"board": design.board.model_copy(update={"vias": new})})
    assert crowded(trial, read_rules(board), *old) == bad


def test_the_room_that_a_footprint_asks_for_is_kept(tmp_path):
    board = fine_package().save(tmp_path, classes=FINE, patterns=[("Fine", "P*")])
    design, rules = open_board(board), read_rules(board)
    assert rules.of("P1").clearance == 0.15
    assert rules.own_gaps["U1", "16"] == 0.2
    pads = {p.number: p for p in design.board.pads if p.ref == "U1"}
    # Beside pin 16, 0.17 mm away: enough for the class, not for the footprint.
    y = pads["16"].y - pads["16"].height / 2 - 0.17 - 0.1
    near = Track(net="P1", x1=16.5, y1=y, x2=20, y2=y, width=0.2, layer="F.Cu")
    trial = design.model_copy(update={"board": design.board.model_copy(update={"tracks": [near]})})
    assert crowded(trial, rules, 0, 0) == {"P1"}


@needs_kicad
def test_an_open_net_of_a_fine_package_is_routed_with_its_room(tmp_path):
    board = fine_package().save(tmp_path / "in", classes=FINE, patterns=[("Fine", "P*")])
    design, rules = open_board(board), read_rules(board)
    routed = route_rest(design, rules, ["P1"], seconds=20)
    assert routed.left == []
    path, _ = put(design, routed.design.board, tmp_path / "out")
    assert [v.text for v in drc(board).new_in(drc(path)) if v.severity == "error"] == []


def test_a_loose_piece_counts_as_open(tmp_path):
    page = half_done()
    page.track("B", (12, 12), (14, 12))
    design = open_board(page.save(tmp_path))
    assert [x.net for x in loose_pieces(design, ["B"])] == ["B"]


@needs_kicad
@pytest.mark.parametrize(("start", "count"), [((7, 9.24), 0), ((7, 9.25), 1)])
def test_copper_that_only_touches_is_open_as_in_kicad(tmp_path, start, count):
    page = half_done()
    page.track("B", start, (12, 14), (19, 14))
    board = page.save(tmp_path)
    assert len(open_links(open_board(board), ["B"])) == count
    assert sum("[B]" in str(v.items) for v in drc(board).open) == count


@needs_kicad
def test_an_area_that_the_routing_cuts_in_two_is_joined_again(tmp_path):
    page = Page()
    page.part("R1", 15, 1.5, [("1", "A", 0, 0, 0.8, 0.8)])
    page.part("R2", 15, 18.5, [("1", "A", 0, 0, 0.8, 0.8)])
    page.part("R3", 5, 10, [("1", "GND", 0, 0, 0.9, 0.9)])
    page.part("R4", 25, 10, [("1", "GND", 0, 0, 0.9, 0.9)])
    page.zone("GND", "F.Cu", ((1, 1), (29, 19)))
    board = page.save(tmp_path / "in")
    report = finish(board, tmp_path / "work", Options(vias=False, texts=False, seconds=30))
    assert [o.net for o in report.open] == ["A"]
    assert report.judged.open_after == len(report.left) == 0
    assert {t.net for t in report.tracks} == {"A", "GND"}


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


def front_only() -> Page:
    """All copper is on the front, and a track of A lies between the two pads of B."""
    page = Page()
    page.part("R1", 5, 10, [("1", "B", 0, 0, 0.9, 0.9)])
    page.part("R2", 25, 10, [("1", "B", 0, 0, 0.9, 0.9)])
    page.track("A", (15, 0.6), (15, 19.4))
    page.part("J1", 15, 5, [("1", "A", 0, 0, 0.8, 0.8)])
    return page


@needs_kicad
def test_a_board_with_copper_on_one_side_gets_none_on_the_other(tmp_path):
    board = front_only().save(tmp_path / "in")
    report = finish(board, tmp_path / "one", Options(vias=False, texts=False))
    assert (len(report.left), report.tracks, report.track_vias) == (1, [], [])
    assert report.side == "F.Cu" and any("F.Cu" in n for n in report.notes)
    both = finish(board, tmp_path / "both", Options(vias=False, texts=False, both_sides=True))
    assert both.left == [] and both.track_vias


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
