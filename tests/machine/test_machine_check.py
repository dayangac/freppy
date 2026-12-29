import pytest

from freppy.machine import check_machine, edge_limit, get_machine
from freppy.machine.shapes import board_shapes, close_pairs, groups, pad_ring
from freppy.models import Board, Design, Label, Machine, Pad, Part, Track, Via, Zone

FAB = Machine(
    name="fab", kind="fab", max_layers=2, min_track=0.2, min_gap=0.2, min_drill=0.3,
    min_annular=0.15, min_via_annular=0.1, edge_clearance=0.3, max_size=(100, 50),
)  # fmt: skip
MILL = Machine(
    name="mill", kind="mill", max_layers=1, min_track=0.4, min_gap=0.4, min_drill=0.8,
    tool_diameter=0.397, plated_holes=False,
)  # fmt: skip


def board(w=20, h=20, **parts) -> Design:
    parts.setdefault("layers", ["F.Cu", "B.Cu"])
    outline = [[(0, 0), (w, 0), (w, h), (0, h)]]
    return Design(name="t", format="kicad", source="t", board=Board(outline=outline, **parts))


def pad(ref="R1", number="1", net="A", x=5.0, y=5.0, w=1.0, h=1.0, **more) -> Pad:
    more.setdefault("layers", ["F.Cu"])
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=w, height=h, **more)


def track(x1, y1, x2, y2, net="A", width=0.3, layer="F.Cu") -> Track:
    return Track(net=net, x1=x1, y1=y1, x2=x2, y2=y2, width=width, layer=layer)


def rules(design, machine=FAB) -> list[str]:
    return [f.rule for f in check_machine(design, machine)]


def gap_between(a: Pad, b: Pad) -> float:
    return close_pairs(board_shapes(board(pads=[a, b])), 100)[0][2]


def test_clean_board_passes():
    pads = [pad(), pad(number="2", net="B", x=7)]
    assert rules(board(pads=pads, tracks=[track(5, 5, 5, 9)])) == []


def test_no_board_has_nothing_to_check():
    assert check_machine(Design(name="t", format="kicad", source="t"), FAB) == []


@pytest.mark.parametrize(
    ("design", "rule"),
    [
        (board(tracks=[track(5, 5, 9, 5, width=0.19)]), "machine.track"),
        (board(pads=[pad(), pad(number="2", net="B", x=6.19)]), "machine.gap"),
        (board(pads=[pad(w=2, h=2, drill=0.29, layers=["*.Cu"])]), "machine.drill"),
        (board(pads=[pad(w=1.28, h=1.28, drill=1, layers=["*.Cu"])]), "machine.annular"),
        (board(vias=[Via(net="A", x=5, y=5, size=0.49, drill=0.3)]), "machine.annular"),
        (board(pads=[pad(x=0.79)]), "machine.edge"),
        (board(pads=[pad(x=30)]), "machine.edge"),
        (board(w=51, h=51), "machine.size"),
        (board(layers=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]), "machine.layers"),
    ],
)
def test_each_limit_is_found(design, rule):
    assert rules(design) == [rule]


def test_limits_themselves_are_allowed():
    design = board(
        w=50, h=100,
        pads=[pad(x=0.8), pad(number="2", net="B", x=2.0),
              pad("J1", net="C", x=9, w=1.3, h=1.3, drill=1, layers=["*.Cu"])],
        tracks=[track(5, 9, 9, 9, width=0.2)],
        vias=[Via(net="A", x=15, y=5, size=0.5, drill=0.3)],
    )  # fmt: skip
    assert rules(design) == []


def test_vias_and_pads_have_their_own_ring_limit():
    ring = {"w": 0.5, "h": 0.5, "drill": 0.3, "layers": ["*.Cu"]}
    assert rules(board(pads=[pad(**ring)])) == ["machine.annular"]
    assert rules(board(vias=[Via(net="A", x=5, y=5, size=0.5, drill=0.3)])) == []
    shared = FAB.model_copy(update={"min_via_annular": None})
    via = board(vias=[Via(net="A", x=5, y=5, size=0.5, drill=0.3)])
    assert rules(via, shared) == ["machine.annular"]


def test_unpublished_limits_are_not_checked():
    design = board(pads=[pad(w=1.02, h=1.02, drill=1, layers=["*.Cu"]), pad("R2", x=0.6)])
    loose = FAB.model_copy(update={"min_annular": None, "edge_clearance": None})
    # Only KiCad's own room at the edge is left, as a warning.
    assert [(f.rule, f.severity) for f in check_machine(design, loose)] == [("machine.edge", "warning")]


def test_without_a_published_edge_limit_kicad_s_own_is_a_warning():
    [found] = check_machine(board(pads=[pad(x=0.9)]), MILL)
    assert found.rule == "machine.edge" and found.severity == "warning"
    assert "KiCad" in found.detail and "0.5" in found.detail
    assert edge_limit(MILL) == 0.5 and edge_limit(FAB) == 0.3
    [crossing] = check_machine(board(pads=[pad(x=0.1)]), MILL)
    assert crossing.severity == "error"


def test_mill_leaves_a_narrow_gap_uncut():
    narrow = board(pads=[pad(), pad(number="2", net="B", x=6.3)])
    found = check_machine(narrow, MILL)
    assert [f.rule for f in found] == ["machine.uncut_gap"]
    assert "shorted" in found[0].detail
    # Wide enough for the tool, but under what the machine does reliably.
    wide = board(pads=[pad(), pad(number="2", net="B", x=6.3985)])
    assert rules(wide, MILL) == ["machine.gap"]


def test_fab_without_a_tool_never_reports_an_uncut_gap():
    assert rules(board(pads=[pad(), pad(number="2", net="B")])) == ["machine.gap"]


def test_mill_holes_are_unplated():
    via = board(vias=[Via(net="A", x=5, y=5, size=2, drill=1)])
    assert rules(via, MILL.model_copy(update={"max_layers": 2})) == ["machine.unplated"]
    lead = pad("J1", w=2, h=2, drill=1, layers=["*.Cu"])
    both = board(
        pads=[lead], tracks=[track(5, 5, 9, 5, width=0.5), track(5, 5, 5, 9, width=0.5, layer="B.Cu")]
    )
    found = check_machine(both, MILL.model_copy(update={"max_layers": 2}))
    assert [(f.rule, f.severity) for f in found] == [("machine.unplated", "warning")]


def test_single_sided_use_of_a_two_layer_file_is_one_layer():
    design = board(pads=[pad("J1", w=2, h=2, drill=1, layers=["*.Cu"])],
                   tracks=[track(5, 5, 9, 5, layer="B.Cu", width=0.5)])  # fmt: skip
    assert rules(design, MILL) == []
    design.board.tracks.append(track(9, 9, 12, 9, width=0.5))
    assert rules(design, MILL) == ["machine.layers"]


def test_layers_keep_copper_apart():
    design = board(tracks=[track(2, 5, 9, 5), track(5, 2, 5, 9, net="B", layer="B.Cu")])
    assert rules(design) == []


def test_unplated_hole_is_an_obstacle_on_every_layer():
    hole = Pad(ref="H1", number="", x=5, y=5, width=3, height=3, drill=3, plated=False)
    design = board(pads=[hole], tracks=[track(6.7, 2, 6.7, 9, layer="B.Cu")])
    assert rules(design) == ["machine.gap"]


def test_cutout_counts_as_an_edge():
    design = board(pads=[pad(x=10, y=10)])
    design.board.outline.append([(10.7, 8), (13, 8), (13, 12), (10.7, 12)])
    assert rules(design) == ["machine.edge"]


def test_exact_distances():
    assert gap_between(pad(), pad("R2", x=7)) == pytest.approx(1)
    turned = pad("R2", x=7, rotation=45)
    assert gap_between(pad(), turned) == pytest.approx(1.5 - 0.5**0.5)
    round_ = pad("R2", x=7, y=7, shape="circle")
    assert gap_between(pad(), round_) == pytest.approx(1.5 * 2**0.5 - 0.5)
    corner = pad("R2", x=7, y=7, shape="roundrect", corner=0.2)
    assert gap_between(pad(), corner) == pytest.approx(1.2 * 2**0.5 - 0.2)
    oval = pad("R2", x=8, w=2, shape="oval")
    assert gap_between(pad(), oval) == pytest.approx(1.5)
    inside = pad("R2", w=0.2, h=0.2)
    assert gap_between(pad(), inside) <= 0


def test_rotation_is_counter_clockwise_with_y_down():
    long = pad(x=10, y=10, w=6, h=0.4, rotation=30)
    up_right = pad("R2", net="B", x=12, y=10 - 2 * 0.57735, w=0.1, h=0.1)
    down_right = pad("R3", net="B", x=12, y=10 + 2 * 0.57735, w=0.1, h=0.1)
    assert gap_between(long, up_right) <= 0 < gap_between(long, down_right)


def test_overlapping_square_pads_are_one_piece_of_copper():
    pads = [pad(), pad("R2", x=5.4, y=5.4), pad("R3", x=9)]
    found = groups(board_shapes(board(pads=pads)))
    assert found[0] == found[1] != found[2]


def test_polygon_pad_with_a_notch():
    loop = [(-2, -2), (2, -2), (2, 2), (1, 2), (1, -1), (-1, -1), (-1, 2), (-2, 2)]
    shape = pad(x=10, y=10, shape="custom", polygons=[loop])
    assert gap_between(shape, pad("R2", net="B", x=10, y=11, w=1, h=1)) == pytest.approx(0.5)
    assert gap_between(shape, pad("R2", net="B", x=8.5, y=11, w=0.2, h=0.2)) <= 0


def test_ring_uses_the_thinnest_side():
    assert pad_ring(pad(w=2, h=1.5, drill=1)) == pytest.approx(0.25)
    assert pad_ring(pad(w=2, h=2, drill=1, shape="circle")) == pytest.approx(0.5)
    assert pad_ring(pad(w=2, h=2, drill=1, drill_offset=(0.3, 0))) == pytest.approx(0.2)
    slot = pad(w=3, h=1.6, drill=2, drill_height=1, shape="oval")
    assert pad_ring(slot) == pytest.approx(0.3)


def test_keepouts_and_pours_are_not_copper_conflicts():
    area = [(4, 4), (12, 4), (12, 12), (4, 12)]
    zones = [Zone(net="B", layers=["F.Cu"], polygon=area),
             Zone(layers=["F.Cu"], polygon=area, keepout=True)]  # fmt: skip
    assert rules(board(pads=[pad()], zones=zones)) == []


def test_repeated_faults_make_one_finding():
    tracks = [track(5, y, 9, y, width=0.1) for y in (5, 7, 9)]
    found = check_machine(board(tracks=tracks), FAB)
    assert len(found) == 1 and "3 places" in found[0].detail


def test_ids_are_stable_and_unique():
    design = board(pads=[pad(), pad(number="2", net="B", x=6.1), pad("R2", net="C", x=7.2)])
    first = [f.id for f in check_machine(design, FAB)]
    assert first == [f.id for f in check_machine(design, FAB)]
    assert len(set(first)) == len(first) == 2


def test_evidence_is_the_profile_source():
    generic = get_machine("generic-fab")
    found = check_machine(board(tracks=[track(5, 5, 9, 5, width=0.05)]), generic)
    assert found[0].evidence == [generic.source]


HOLES = FAB.model_copy(update={"min_gap": 0.1, "min_hole_gap": 0.5})
LEAD = {"w": 1.6, "h": 1.6, "drill": 1, "layers": ["*.Cu"]}


@pytest.mark.parametrize(
    "hole",
    [
        {"pads": [pad("J1", net="B", x=10, y=10, **LEAD)]},
        {"pads": [pad("H1", "", None, 10, 10, 1, 1, drill=1, plated=False, layers=["*.Cu"])]},
        {"vias": [Via(net="B", x=10, y=10, size=1.6, drill=1)]},
    ],
    ids=["plated pad", "unplated", "via"],
)
@pytest.mark.parametrize("kind", ["track", "pad", "via"])
def test_copper_keeps_its_distance_from_every_foreign_hole(hole, kind):
    def near(gap):
        x = 10 + 0.5 + gap
        parts = {k: list(v) for k, v in hole.items()}
        if kind == "track":
            parts["tracks"] = [track(x + 0.15, 5, x + 0.15, 15)]
        elif kind == "pad":
            parts.setdefault("pads", []).append(pad(x=x + 0.5, y=10))
        else:
            parts.setdefault("vias", []).append(Via(net="A", x=x + 0.7, y=10, size=1.4, drill=0.3))
        return board(**parts)

    assert rules(near(0.5), HOLES) == []
    assert rules(near(0.49), HOLES) == ["machine.hole_gap"]


@pytest.mark.parametrize("plated", [True, False])
def test_an_unpublished_hole_limit_falls_back_to_the_default_of_kicad(plated):
    unpublished = HOLES.model_copy(update={"min_hole_gap": None})

    def near(gap):
        hole = pad("J1", "1", "B" if plated else None, 10, 10, 1, 1, drill=1,
                   layers=["*.Cu"], plated=plated)  # fmt: skip
        return check_machine(board(pads=[hole], tracks=[track(x := 10.65 + gap, 5, x, 15)]), loose)

    loose = unpublished.model_copy(update={"min_annular": None})
    assert [f for f in near(0.25) if "gap" in f.rule] == []
    (found,) = [f for f in near(0.24) if "gap" in f.rule]
    assert (found.rule, found.severity) == ("machine.hole_gap", "warning")
    assert "KiCad's default" in found.detail and "0.25 mm" in found.detail
    assert "fab needs" not in found.detail and found.evidence == []
    # Under the copper gap the maker did publish, that one error is enough.
    (found,) = [f for f in near(0.05) if "gap" in f.rule and f.severity == "error"]
    assert found.rule == "machine.gap"


def test_hole_finding_names_both_sides_and_the_limit():
    design = board(pads=[pad("J1", net="B", x=10, y=10, **LEAD)], tracks=[track(11.05, 5, 11.05, 15)])
    (found,) = check_machine(design, HOLES)
    assert found.title == "A track is too close to the hole of J1.1"
    assert "0.4 mm" in found.detail and "0.5 mm" in found.detail
    assert {loc.net for loc in found.locations} == {"A", "B"}


def test_a_hole_is_no_obstacle_to_its_own_copper():
    design = board(
        pads=[
            pad("J1", net="A", x=10, y=10, **LEAD),
            pad("J1", net="A", x=10.9, y=10),
            pad("J2", net=None, x=15, y=10, **LEAD),
            pad("J3", "", None, 5, 15, **LEAD | {"plated": False}),
        ],
        vias=[Via(net=None, x=5, y=5, size=0.6, drill=0.3)],
        tracks=[track(10, 5, 10, 15)],
    )
    assert rules(design, HOLES) == []


def test_two_unnumbered_holes_of_one_part_are_two_pads():
    ring = LEAD | {"plated": False}
    near = [pad("J3", "", None, x, 5, **ring) for x in (5, 6.7)]
    assert rules(board(pads=near), HOLES) == ["machine.hole_gap"]


def test_a_part_with_pads_near_its_own_holes_gets_one_warning():
    peg = pad("J1", "", None, 10, 10, 1, 1, drill=1, plated=False, layers=["*.Cu"])
    legs = [pad("J1", n, n, 10 + x, 10) for n, x in (("1", 1.4), ("2", -1.45))]
    (found,) = check_machine(board(pads=[peg, *legs]), HOLES)
    assert (found.rule, found.severity) == ("machine.hole_gap", "warning")
    assert "0.4 mm" in found.detail and "footprint" in found.detail and "2 places" in found.detail
    # Under the plain copper gap it is a fault whoever drew it.
    legs[0].x = 11.05
    severities = [f.severity for f in check_machine(board(pads=[peg, *legs]), HOLES)]
    assert sorted(severities) == ["error", "warning"]


def test_one_place_by_a_hole_is_reported_once():
    hole = pad("H1", "", None, 10, 10, 1, 1, drill=1, plated=False, layers=["*.Cu"])
    design = board(pads=[hole], tracks=[track(10.7, 5, 10.7, 15)])
    assert rules(design, HOLES) == ["machine.hole_gap"]
    assert rules(design, FAB) == ["machine.gap"]


def test_a_hole_without_a_ring_is_not_copper():
    hole = pad("H1", "", None, 10, 0.75, 1, 1, drill=1, plated=False, layers=["*.Cu"])
    assert rules(board(pads=[hole])) == []


def tie(joined, **nets) -> Design:
    names = {"1": "A", "2": "B"} | nets
    design = board(pads=[pad("NT1", n, net, 5 + i, 5) for i, (n, net) in enumerate(names.items())])
    design.parts = [Part(ref="NT1", joined=joined)]
    return design


def test_nets_that_a_part_joins_may_touch_there():
    assert rules(tie([])) == ["machine.gap"]
    assert rules(tie([["1", "2"]])) == []
    assert rules(tie([["1", "2"]]), MILL) == []


def test_a_tie_excuses_only_its_own_nets_and_only_at_its_part():
    third = tie([["1", "2"]], **{"3": "C"})
    (found,) = check_machine(third, FAB)
    assert {loc.pin for loc in found.locations} == {"2", "3"}

    elsewhere = tie([["1", "2"]])
    elsewhere.board.pads += [pad("R1", "1", "A", 10, 10), pad("R1", "2", "B", 11, 10)]
    (found,) = check_machine(elsewhere, FAB)
    assert {loc.ref for loc in found.locations} == {"R1"}

    tracks = tie([["1", "2"]])
    tracks.board.tracks = [track(5, 5, 9, 5), track(9, 5, 9, 9, net="C")]
    (found,) = check_machine(tracks, FAB)
    assert {loc.net for loc in found.locations} == {"A", "C"}


def test_small_reference_text_is_a_warning():
    fine = FAB.model_copy(update={"min_text": 1.0, "min_text_width": 0.15})
    design = board()

    def text(machine=fine, **label):
        design.parts = [Part(ref="R1", label=Label(x=5, y=5, **label))]
        return [(f.rule, f.severity) for f in check_machine(design, machine)]

    assert text() == []
    assert text(size=0.9) == [("machine.text", "warning")]
    assert text(thickness=0.12) == [("machine.text_width", "warning")]
    assert text(size=0.5, thickness=0.1, hidden=True) == []
    assert text(FAB, size=0.5, thickness=0.05) == []


def test_a_hair_too_close_to_the_edge_is_a_fault_because_kicad_lets_nothing_pass_there():
    def near(short):
        return [
            f.detail for f in check_machine(board(pads=[pad(x=0.8 - short)]), FAB)
            if f.rule == "machine.edge"
        ]  # fmt: skip

    assert near(0) == [] and near(1e-7) == []
    [detail] = near(0.0002)
    assert "0.2998 mm" in detail
