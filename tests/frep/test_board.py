import json
import math

import numpy as np
import pytest

from freppy.frep import Polygon, check_field, from_design, from_json, net_colour, render
from freppy.models import Board, Copper, Design, Net, Node, Pad, Track, Via, Zone

SQUARE = [[(0, 0), (30, 0), (30, 20), (0, 20)]]


def pad(ref, number, net, x, y, w=1.0, h=1.0, **kw):
    kw.setdefault("layers", ["F.Cu"])
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=w, height=h, **kw)


def design(outline=SQUARE, layers=("F.Cu", "B.Cu"), nets=(), **kw):
    board = Board(outline=outline, layers=list(layers), **kw)
    return Design(name="t", format="kicad", source="", nets=list(nets), board=board)


def check(d, clearance=0.2, **kw):
    return check_field(from_design(d), clearance, **kw)


def rules(findings):
    return [f.rule for f in findings]


def test_two_overlapping_1206_resistors_are_a_short():
    def r1206(ref, x, y, a, b):
        return [pad(ref, "1", a, x - 1.5, y, 1.2, 1.8), pad(ref, "2", b, x + 1.5, y, 1.2, 1.8)]

    d = design(pads=r1206("R1", 10, 10, "A", "B") + r1206("R2", 10.5, 10.6, "C", "D"))
    found = check(d)
    assert rules(found) == ["frep_short", "frep_short"]
    pairs = {frozenset((loc.ref, loc.pin) for loc in f.locations) for f in found}
    assert pairs == {
        frozenset({("R1", "1"), ("R2", "1")}),
        frozenset({("R1", "2"), ("R2", "2")}),
    }
    for f in found:
        assert {loc.net for loc in f.locations} in ({"A", "C"}, {"B", "D"})
        field = from_design(d)
        for loc in f.locations:
            assert field.pad(loc.ref, loc.pin).distance(loc.x, loc.y) < 0


@pytest.mark.parametrize("space", [0.05, 0.15, 0.199, 0.2, 0.25])
@pytest.mark.parametrize("angle", [0, 30, 90, 217])
def test_known_gap(space, angle):
    t = math.radians(angle)
    x, y = 10 + (1.5 + space) * math.cos(t), 10 - (1.5 + space) * math.sin(t)
    d = design(
        pads=[
            pad("R1", "1", "A", 10, 10, 2, 1, rotation=angle),
            pad("R2", "1", "B", x, y, 1, 3, rotation=angle),
        ]
    )
    found = check(d)
    if space >= 0.2:
        assert found == []
        return
    (f,) = found
    assert f.rule == "frep_clearance"
    assert f"{space:.3f} mm at" in f.detail
    mid = 1 + space / 2
    assert f.locations[0].x == pytest.approx(10 + mid * math.cos(t), abs=1.6)
    field = from_design(d)
    a, b = field.pad("R1", "1"), field.pad("R2", "1")
    at = f.locations[0].x, f.locations[0].y
    assert a.distance(*at) == pytest.approx(space / 2, abs=1e-3)
    assert b.distance(*at) == pytest.approx(space / 2, abs=1e-3)


def test_rotation_turns_the_kicad_way():
    field = from_design(design(pads=[pad("U1", "1", "A", 10, 10, 4, 0.5, rotation=30)]))
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    assert field.pad("U1", "1").distance(10 + 1.8 * c, 10 - 1.8 * s) < 0
    assert field.pad("U1", "1").distance(10 + 1.8 * c, 10 + 1.8 * s) > 0


def test_pad_polygons_rotate_with_the_pad():
    tri = [(0, 0), (3, 0), (0, 1)]
    field = from_design(
        design(pads=[pad("U1", "1", "A", 10, 10, rotation=90, polygons=[tri], shape="custom")])
    )
    shape = field.pad("U1", "1")
    assert shape.distance(10.1, 7.5) < 0
    assert shape.distance(12.5, 10.1) > 0
    assert field.copper[0].exact


def test_missing_shape_lowers_confidence():
    d = design(
        pads=[
            pad("U1", "1", "A", 10, 10, 2, 2, shape="custom"),
            pad("U2", "1", "B", 12.1, 10, 2, 2),
        ]
    )
    (f,) = check(d)
    assert f.confidence < 1
    assert "bounding rectangle" in f.detail


def test_layers_keep_copper_apart():
    d = design(pads=[pad("R1", "1", "A", 10, 10), pad("R2", "1", "B", 10, 10, layers=["B.Cu"])])
    assert check(d) == []
    d.board.vias.append(Via(net="C", x=10, y=10, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"]))
    assert rules(check(d)) == ["frep_short", "frep_short"]


def test_through_via_touches_inner_layers_and_blind_via_does_not():
    layers = ["F.Cu", "B.Cu", "In2.Cu", "In1.Cu"]
    track = Track(net="A", x1=5, y1=5, x2=15, y2=5, width=0.2, layer="In2.Cu")
    through = Via(net="B", x=10, y=5, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
    blind = through.model_copy(update={"layers": ["F.Cu", "In1.Cu"]})
    assert from_design(design(layers=layers)).layers == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert rules(check(design(layers=layers, tracks=[track], vias=[through]))) == ["frep_short"]
    assert check(design(layers=layers, tracks=[track], vias=[blind])) == []


def test_shape_swallowed_by_a_polygon_pad_is_a_short():
    big = [(-5, -5), (5, -5), (5, 5), (-5, 5)]
    d = design(
        pads=[pad("U1", "9", "GND", 10, 10, polygons=[big])],
        vias=[Via(net="VCC", x=10, y=10, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])],
    )
    assert rules(check(d)) == ["frep_short"]


def routed(**kw):
    return {
        "pads": [pad("R1", "1", "A", 5, 5), pad("R2", "1", "A", 15, 5, layers=["B.Cu"])],
        "tracks": [
            Track(net="A", x1=5, y1=5, x2=10, y2=5, width=0.25, layer="F.Cu"),
            Track(net="A", x1=10, y1=5, x2=15, y2=5, width=0.25, layer="B.Cu"),
        ],
    } | kw


def test_net_needs_its_via():
    (f,) = check(design(**routed()))
    assert f.rule == "frep_unconnected"
    assert {(loc.ref, loc.x) for loc in f.locations} == {("R1", 5), ("R2", 15)}
    via = Via(net="A", x=10, y=5, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
    assert check(design(**routed(vias=[via]))) == []


def test_unplated_hole_does_not_join_layers():
    hole = {"layers": ["F.Cu", "B.Cu"], "drill": 0.6}
    joined = routed()["pads"] + [pad("J1", "1", "A", 10, 5, **hole)]
    assert check(design(**routed(pads=joined))) == []
    joined[-1] = pad("J1", "1", "A", 10, 5, plated=False, **hole)
    assert "frep_unconnected" in rules(check(design(**routed(pads=joined))))


def test_mounting_hole_has_no_copper():
    d = design(
        pads=[
            pad("H1", "", None, 5, 5, 3, 3, drill=3, plated=False, shape="circle", layers=["*.Cu"])
        ],
        tracks=[Track(net="A", x1=1, y1=5, x2=9, y2=5, width=0.2, layer="F.Cu")],
    )
    field = from_design(d)
    assert [c.kind for c in field.copper] == ["track"]
    assert len(field.drills) == 1


def test_net_from_netlist_reaches_pads_without_one():
    nets = [Net(name="A", nodes=[Node(ref="R1", pin="1"), Node(ref="R2", pin="1")])]
    d = design(nets=nets, pads=[pad("R1", "1", None, 5, 5), pad("R2", "1", None, 9, 5)])
    assert rules(check(d)) == ["frep_unconnected"]


def test_zone_outline_is_not_copper():
    pads = [pad("R1", "1", "GND", 5, 5), pad("R2", "1", "GND", 15, 5), pad("R3", "1", "A", 10, 10)]
    zone = Zone(net="GND", layers=["F.Cu"], polygon=[(1, 1), (25, 1), (25, 15), (1, 15)])
    d = design(pads=pads, zones=[zone])
    (f,) = check(d)
    assert (f.rule, f.severity) == ("frep_zone_fill", "info")
    assert "not proven" in f.detail
    field = from_design(d)
    assert field.layer("F.Cu").distance(20, 13) > 0
    d.board.zones[0].layers = ["B.Cu"]
    assert rules(check(d)) == ["frep_unconnected"]


AREA = [(1, 1), (25, 1), (25, 15), (1, 15)]
ROUND_R3 = [(9, 9), (11, 9), (11, 11), (9, 11)]


def keyhole(outer, hole):
    """One loop that reaches the hole through a slit of no width, as KiCad saves fills."""
    return [*outer, outer[0], *hole, hole[0]]


def filled_board(*loops, gap_net="A"):
    pads = [pad("R1", "1", "GND", 5, 5), pad("R2", "1", "GND", 15, 5)]
    pads.append(pad("R3", "1", gap_net, 10, 10))
    zone = Zone(net="GND", layers=["F.Cu"], polygon=AREA, filled={"F.Cu": [*loops]})
    return design(pads=pads, zones=[zone])


def test_saved_fill_connects_and_keeps_its_distance():
    d = filled_board(keyhole(AREA, ROUND_R3))
    before = d.model_dump()
    field = from_design(d)
    assert check_field(field, 0.4) == []
    assert field.layer("F.Cu").distance(20, 13) == pytest.approx(-2)
    assert field.layer("F.Cu").distance(10, 9.2) == pytest.approx(0.2)
    (f,) = check(d, 0.6)
    assert f.rule == "frep_clearance"
    assert "Gap is 0.500 mm" in f.detail
    assert {loc.net for loc in f.locations} == {"A", "GND"}
    assert d.model_dump() == before


def test_saved_fill_over_a_foreign_pad_is_a_short():
    (f,) = check(filled_board(AREA))
    assert f.rule == "frep_short"


def test_islands_of_a_saved_fill_do_not_connect():
    left = [(1, 1), (8, 1), (8, 15), (1, 15)]
    right = [(12, 1), (25, 1), (25, 15), (12, 15)]
    d = filled_board(left, right)
    assert rules(check(d)) == ["frep_unconnected"]
    d.board.tracks = [Track(net="GND", layer="F.Cu", width=0.3, x1=7, y1=3, x2=13, y2=3)]
    assert check(d) == []


def test_an_unfilled_zone_beside_a_filled_one_is_still_unproven():
    d = filled_board([(1, 1), (8, 1), (8, 15), (1, 15)])
    d.board.zones.append(Zone(net="GND", layers=["F.Cu"], polygon=AREA))
    assert rules(check(d)) == ["frep_zone_fill"]


def test_large_fill_matches_the_plain_sum_over_its_edges():
    angle = np.linspace(0, 2 * math.pi, 6000, endpoint=False)
    reach = 9 + 0.5 * np.sin(40 * angle)
    loop = np.column_stack([15 + reach * np.cos(angle), 10 + reach * np.sin(angle)])
    shape = Polygon((tuple(map(tuple, loop)),))
    x, y = np.random.default_rng(0).uniform((0, 0), (30, 20), (400, 2)).T
    a, b = loop, np.roll(loop, -1, axis=0)
    p = np.column_stack([x, y])[:, None]
    t = np.clip(((p - a) * (b - a)).sum(-1) / ((b - a) ** 2).sum(-1), 0, 1)[..., None]
    plain = np.hypot(*np.moveaxis(p - a - t * (b - a), -1, 0)).min(axis=1)
    radius, turn = np.hypot(x - 15, y - 10), np.arctan2(y - 10, x - 15)
    inside = radius < 9 + 0.5 * np.sin(40 * turn)
    clear = plain > 0.01
    d, gx, gy = shape.gradient(x, y)
    assert np.abs(d) == pytest.approx(plain, abs=1e-9)
    assert ((d < 0) == inside)[clear].all()
    ahead = shape.distance(x + 1e-6 * gx, y + 1e-6 * gy)
    assert np.median(np.abs((ahead - d) / 1e-6 - 1)) < 1e-3


def test_copper_drawings_are_copper():
    d = design(pads=[pad("R1", "1", "A", 5, 5)])
    d.board.copper = [Copper(ref="", layer="F.Cu", polygon=[(5.6, 4), (8, 4), (8, 6), (5.6, 6)])]
    (f,) = check(d)
    assert f.rule == "frep_clearance"
    assert "Gap is 0.100 mm" in f.detail
    # A footprint's own drawing, such as an antenna or a net tie, belongs with its pads.
    d.board.copper[0].ref = "R1"
    assert check(d) == []


def test_routing_that_reaches_no_pad_is_flagged():
    pads = [pad("R1", "1", "A", 5, 5), pad("R2", "1", "A", 5.8, 5), pad("R3", "1", "B", 25, 5)]
    d = design(pads=pads)
    d.board.tracks = [
        Track(net="A", layer="F.Cu", width=0.5, x1=10, y1=5, x2=15, y2=5),
        Track(net="A", layer="F.Cu", width=0.5, x1=15, y1=5, x2=15, y2=9),
    ]
    (f,) = check(d)
    assert (f.rule, f.severity) == ("frep_loose_copper", "warning")
    assert f.detail.startswith("One piece")
    d.board.tracks.append(Track(net="A", layer="F.Cu", width=0.5, x1=5.8, y1=5, x2=10, y2=5))
    assert check(d) == []


def test_a_track_that_overlaps_a_pad_edge_is_connected():
    """KiCad joins any copper that touches, wherever the track ends."""
    pads = [pad("R1", "1", "A", 5, 5), pad("R2", "1", "A", 15, 5)]
    d = design(pads=pads)
    d.board.tracks = [Track(net="A", layer="F.Cu", width=0.5, x1=5.7, y1=5, x2=15, y2=5)]
    assert check(d) == []


def test_keepout_is_not_a_zone():
    area = [(1, 1), (25, 1), (25, 15), (1, 15)]
    d = design(zones=[Zone(net="A", layers=["F.Cu"], polygon=area, keepout=True)])
    assert from_design(d).zones == ()


def test_copper_outside_outline():
    d = design(
        pads=[
            pad("R1", "1", "A", 0.2, 5),
            pad("R2", "1", "B", 40, 5),
            pad("R3", "1", "C", 0.6, 9),
            pad("R4", "1", "D", 15, 10),
        ]
    )
    found = {f.locations[0].ref: f.rule for f in check(d)}
    assert found == {"R1": "frep_outline", "R2": "frep_outline"}
    found = {f.locations[0].ref: f.rule for f in check(d, edge_clearance=0.2)}
    assert found["R3"] == "frep_edge_clearance"


def test_copper_over_a_cutout():
    outline = [*SQUARE, [(10, 8), (14, 8), (14, 12), (10, 12)]]
    d = design(outline=outline, pads=[pad("R1", "1", "A", 12, 10), pad("R2", "1", "B", 5, 10)])
    (f,) = check(d)
    assert (f.rule, f.locations[0].ref) == ("frep_outline", "R1")


def test_ids_are_stable_and_unique():
    d = design(
        pads=[
            pad("R1", "1", "A", 10, 10),
            pad("R2", "1", "B", 10.5, 10),
            pad("R3", "1", "C", 11.0, 10),
        ]
    )
    ids = [f.id for f in check(d)]
    assert len(set(ids)) == 3
    d.board.pads.reverse()
    assert {f.id for f in check(d)} == set(ids)


def test_pads_sharing_a_number_get_their_own_findings():
    twins = [pad("J1", "S", "GND", x, 10) for x in (5, 15)]
    d = design(pads=[*twins, *(pad(f"R{x}", "1", "A", x, 10) for x in (5, 15))])
    big = [pad("R1", "1", "A", 10, 10, 12, 1)]
    for pads in (d.board.pads, twins + big):
        found = [f for f in check(design(pads=pads)) if f.rule == "frep_short"]
        assert len({f.id for f in found}) == len(found) == 2


def test_bad_shapes_are_reported_not_hidden():
    d = design(
        outline=[[(0, 0), (1, 1)]],
        pads=[pad("R1", "1", "A", 5, 5, 0, 1), pad("R2", "1", "B", 9, 5)],
    )
    (f,) = check(d)
    assert f.rule == "frep_skipped"
    assert "R1.1" in f.detail and "outline" in f.detail


def test_empty_designs():
    assert check_field(from_design(Design(name="e", format="kicad", source="")), 0.2) == []
    assert check(design(outline=[])) == []


def test_fields_keep_tags_and_round_trip():
    field = from_design(design(**routed()))
    top = field.layer("F.Cu")
    _, who = top.owner(5, 5.4)
    tag = top.leaves[int(who)].tag
    assert (tag.net, tag.ref, tag.pin, tag.layer, tag.kind) == ("A", "R1", "1", "F.Cu", "pad")
    assert field.net("F.Cu", "B") is None
    assert field.net("B.Cu", "A").distance(15, 5) < 0
    assert from_json(json.dumps(top.to_dict())) == top


def test_render_colours_by_net():
    d = design(
        pads=[
            pad("R1", "1", "A", 5, 5, 2, 2),
            pad("R2", "1", "B", 10, 5, 2, 2, drill=0.8, layers=["F.Cu", "B.Cu"]),
        ]
    )
    field = from_design(d)
    image = render(field, "F.Cu", dpi=254)
    assert image.dtype == np.uint8 and image.shape == (200, 300, 4)
    assert tuple(image[45, 45]) == (*net_colour("A"), 255)
    assert tuple(image[42, 100]) == (*net_colour("B"), 255)
    assert image[50, 100, 3] == 0
    assert net_colour("A") != net_colour("B")
    assert tuple(render(field, "B.Cu", dpi=254)[45, 45]) != (*net_colour("A"), 255)
    with pytest.raises(ValueError):
        render(field, "F.Mask")
