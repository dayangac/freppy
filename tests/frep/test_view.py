import base64
import re
import struct
import zlib

import numpy as np
import pytest

from freppy import frep as F
from freppy.frep.view import COPPER, FAR, HOLE, field_map, part_field, picture, program
from freppy.models import Board, Copper, Design, Pad, Track, Via, Zone

OUTLINE = [[(10, 20), (50, 20), (50, 45), (10, 45)]]


def field(**board):
    board.setdefault("outline", OUTLINE)
    board.setdefault("layers", ["F.Cu", "B.Cu"])
    design = Design(name="t", format="kicad", source="t.kicad_pcb", board=Board(**board))
    return F.from_design(design)


def pad(x, y, net=None, ref="R1", number="1", w=1.0, h=0.6, **kw):
    kw.setdefault("layers", ["F.Cu"])
    return Pad(ref=ref, number=number, net=net, x=x, y=y, width=w, height=h, **kw)


def arrays(m):
    def read(text, kind="<i2"):
        return np.frombuffer(base64.b64decode(text), kind).reshape(m.height, m.width)

    outline = read(m.outline) if m.outline else None
    return read(m.distance), read(m.nearest, "<u2"), read(m.other), outline


def points(m):
    return np.meshgrid(m.x + np.arange(m.width) * m.step, m.y + np.arange(m.height) * m.step)


def microns(d):
    return np.clip(d * 1000, -32767, 32767)


def at(m, x, y):
    return round((y - m.y) / m.step), round((x - m.x) / m.step)


def brute(f, layer, m):
    x, y = points(m)
    each = [
        f.net(layer, n).distance(x, y) if f.net(layer, n) else np.full(x.shape, np.inf)
        for n in m.nets
    ]
    return np.stack([*each, np.full(x.shape, np.inf)])


def agrees(f, layer, px):
    m = field_map(f, layer, px)
    d, nearest, other, _ = arrays(m)
    per_net = brute(f, layer, m)
    ranked = np.sort(per_net, axis=0)
    assert np.abs(d - microns(ranked[0])).max() <= 1
    assert np.abs(other - microns(ranked[1])).max() <= 1
    chosen = np.take_along_axis(per_net, nearest[None].astype(int), 0)[0]
    assert np.abs(microns(chosen) - microns(ranked[0])).max() <= 1
    return m


def random_board(seed, parts=30):
    rng = np.random.default_rng(seed)
    nets = [None, "GND", "VCC", "A", "B", "C"]

    def net():
        return nets[rng.integers(len(nets))]

    def spot():
        return float(rng.uniform(9, 52)), float(rng.uniform(19, 46))

    pads = []
    for i in range(parts):
        x, y = spot()
        for k in range(2):
            shape = ["rect", "circle", "oval", "roundrect"][rng.integers(4)]
            turn = float(rng.choice([0, 90, 30, 211.5]))
            pads.append(
                pad(x + 1.5 * k, y, net(), f"R{i}", str(k + 1), shape=shape, corner=0.1,
                    rotation=turn)
            )  # fmt: skip
    pads.append(pad(30, 30, "A", "U1", "1", polygons=[[(0, 0), (2, 0), (0, 2)]], rotation=20))
    tracks = [
        Track(net=net() or "", x1=a[0], y1=a[1], x2=b[0], y2=b[1], width=0.25, layer="F.Cu")
        for a, b in ((spot(), spot()) for _ in range(parts))
    ]
    vias = [
        Via(net="GND", x=x, y=y, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])
        for x, y in (spot() for _ in range(5))
    ]
    turns = np.sort(rng.uniform(0, 2 * np.pi, 400))
    size = rng.uniform(4, 11, 400)
    blob = [(30 + r * np.cos(t), 32 + r * np.sin(t)) for r, t in zip(size, turns, strict=True)]
    zone = Zone(net="GND", layers=["F.Cu"], polygon=blob, filled={"F.Cu": [blob]})
    return field(pads=pads, tracks=tracks, vias=vias, zones=[zone])


@pytest.mark.parametrize("seed", range(6))
def test_equals_the_plain_evaluation(seed):
    f = random_board(seed)
    agrees(f, "F.Cu", [150, 333, 700][seed % 3])
    agrees(f, "B.Cu", 120)


def test_a_board_of_200_parts():
    agrees(random_board(9, parts=200), "F.Cu", 400)


def test_signs_units_and_y_down():
    f = field(pads=[pad(20, 25, "A", w=2, h=1), pad(26, 40, "B", number="2", w=2, h=1)])
    m = field_map(f, "F.Cu", 420)
    d, nearest, other, outline = arrays(m)
    assert (m.width, m.step) == (420, pytest.approx(0.1))
    assert (m.x, m.y) == (pytest.approx(9.05), pytest.approx(19.05))
    inside, below = at(m, 20.05, 25.05), at(m, 20.05, 27.05)
    assert d[inside] == pytest.approx(-450, abs=1)
    assert m.nets[nearest[inside]] == "A"
    assert d[below] == pytest.approx(1550, abs=1)
    assert m.nets[nearest[at(m, 26, 39)]] == "B"
    assert other[inside] == pytest.approx(1000 * np.hypot(4.95, 14.45), abs=1)
    assert outline[at(m, 10.55, 30)] == pytest.approx(-550, abs=1)
    assert outline[at(m, 9.55, 30)] == pytest.approx(450, abs=1)


def test_no_other_net_and_far_points_stay_in_range():
    f = field(pads=[pad(11, 21, "A")], outline=[[(0, 0), (90, 0), (90, 60), (0, 60)]])
    d, _, other, _ = arrays(field_map(f, "F.Cu", 100))
    assert (other == 32767).all()
    assert d.max() == 32767


def test_layer_without_copper():
    m = field_map(field(pads=[pad(20, 25, "A")]), "B.Cu", 100)
    d, nearest, other, outline = arrays(m)
    assert m.nets == [None]
    assert (d == 32767).all() and (other == 32767).all() and (nearest == 0).all()
    assert outline.min() < 0 < outline.max()


def test_board_without_outline():
    m = field_map(field(pads=[pad(20, 25, "A")], outline=[]), "F.Cu", 100)
    assert m.outline is None
    assert m.width * m.step == pytest.approx(3)
    assert m.x - m.step / 2 == pytest.approx(18.5)


def test_zone_without_a_saved_fill_is_not_copper():
    zone = Zone(net="GND", layers=["F.Cu"], polygon=OUTLINE[0])
    m = field_map(field(pads=[pad(20, 25, "A")], zones=[zone]), "F.Cu", 100)
    assert m.nets == ["A"]
    assert arrays(m)[0][at(m, 40, 40)] > 0


def test_unknown_layer_and_size():
    f = field(pads=[pad(20, 25, "A")])
    with pytest.raises(ValueError, match="layer"):
        field_map(f, "In7.Cu")
    for px in (0, 1601):
        with pytest.raises(ValueError, match="px"):
            field_map(f, "F.Cu", px)


def test_long_narrow_board_stays_small():
    m = field_map(field(outline=[[(0, 0), (5, 0), (5, 900), (0, 900)]]), "F.Cu", 200)
    assert m.height <= 400
    assert m.width * m.step >= 7 - m.step


GAP = [(20, 30), (24, 30), (24, 34), (20, 34)]
SQUARE = [(12, 22), (48, 22), (48, 43), (12, 43)]


@pytest.mark.parametrize(
    "loop",
    [
        # One slit from the left side to the hole.
        [(12, 22), (48, 22), (48, 43), (12, 43), (12, 34), (20, 34), (24, 34), (24, 30), (20, 30),
         (20, 34), (12, 34)],
        # The slit runs along the hole's own lower side, so its two sides differ in length.
        [(12, 22), (48, 22), (48, 43), (12, 43), (12, 34), (24, 34), (24, 30), (20, 30), (20, 34),
         (12, 34)],
        # A sloping slit.
        [(12, 22), (20, 30), (20, 34), (24, 34), (24, 30), (20, 30), (12, 22), (48, 22), (48, 43),
         (12, 43)],
    ],
)  # fmt: skip
def test_slits_are_closed(loop):
    zone = Zone(net="GND", layers=["F.Cu"], polygon=SQUARE, filled={"F.Cu": [loop]})
    m = field_map(field(zones=[zone]), "F.Cu", 300)
    truth = F.Polygon((tuple(SQUARE), tuple(GAP))).distance(*points(m))
    assert np.abs(arrays(m)[0] - microns(truth)).max() <= 1


def test_part_formula():
    f = field(
        pads=[
            pad(3.1, 4, "A", w=1.2, rotation=90),
            pad(5, 4, "B", number="2", w=0.8, h=0.8, shape="circle"),
            pad(7, 4, number="3\n4", w=1.5, h=1, shape="oval"),
            pad(9, 4, number="5", shape="roundrect", corner=0.15),
            pad(11, 4, number="6", polygons=[[(0, 0), (1, 0), (0, 1)]]),
        ]
    )
    p = part_field(f, "R1", "R_0603")
    assert p.footprint == "R_0603"
    assert p.text.splitlines() == [
        "union(",
        "  rect(1.2, 0.6) at (3.1, 4) rotated 90,  # 1",
        "  circle(0.4) at (5, 4),  # 2",
        "  pill(1.5, 1) at (7, 4),  # 3 4",
        "  rect(1, 0.6, corner 0.15) at (9, 4),  # 5",
        "  polygon((11, 4), (12, 4), (11, 5))  # 6",
        ")",
    ]
    shape = F.from_dict(p.tree)
    assert [leaf.tag.pin for leaf in shape.leaves] == ["1", "2", "3\n4", "5", "6"]
    x, y = np.meshgrid(np.linspace(2, 12, 90), np.linspace(3, 6, 40))
    assert np.allclose(shape.distance(x, y), f.layer("F.Cu").distance(x, y))
    assert list(p.loops) == ["F.Cu"] and len(p.loops["F.Cu"]) == 5


def test_part_loops_lie_on_the_zero_line():
    f = field(
        pads=[
            pad(20, 25, "A", rotation=30, shape="roundrect", corner=0.2),
            pad(24, 25, "B", number="2", layers=["*.Cu"], drill=0.4),
            pad(24.4, 25.3, "B", number="2"),
        ]
    )
    p = part_field(f, "R1")
    assert [len(p.loops[n]) for n in ("F.Cu", "B.Cu")] == [2, 1]
    assert re.search(r"# 2 F.Cu/B.Cu$", p.text, re.MULTILINE)
    for layer, loops in p.loops.items():
        for loop in loops:
            assert np.abs(f.layer(layer).distance(*np.array(loop).T)).max() < 2e-3


def test_drawing_of_a_part_and_unknown_part():
    f = field(copper=[Copper(layer="F.Cu", polygon=[(1, 1), (2, 1), (1, 2)], ref="AE1")])
    assert part_field(f, "AE1").text == "polygon((1, 1), (2, 1), (1, 2))"
    with pytest.raises(ValueError, match="R9"):
        part_field(f, "R9")


def pixels(png):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    wide, high = struct.unpack(">II", png[16:24])
    size = struct.unpack(">I", png[33:37])[0]
    assert png[37:41] == b"IDAT"
    rows = np.frombuffer(zlib.decompress(png[41 : 41 + size]), np.uint8).reshape(high, -1)
    assert (rows[:, 0] == 0).all()
    return rows[:, 1:].reshape(high, wide, 3)


@pytest.mark.parametrize("box", [None, (28, 30, 32, 33), (29, 31, 29.2, 31.1), (0, 0, 5, 5)])
def test_picture_equals_the_plain_evaluation(box):
    f = random_board(3)
    png, (x0, y0, x1, y1) = picture(f, 300, box, fills=True)
    got = pixels(png)
    high, wide, _ = got.shape
    step = (x1 - x0) / wide
    assert (y1 - y0) / high == pytest.approx(step)
    x, y = np.meshgrid(x0 + (np.arange(wide) + 0.5) * step, y0 + (np.arange(high) + 0.5) * step)
    image = np.full((high, wide, 3), 255.0)
    holes = F.Union(tuple(d.node for d in f.drills))
    layers = (f.outline, (0, 0, 0)), (f.layer("B.Cu"), FAR), (f.layer("F.Cu"), COPPER)
    for shape, colour in (*layers, (holes, HOLE)):
        cover = np.clip(0.5 - shape.distance(x, y) / step, 0, 1)[..., None]
        image = image * (1 - cover) + np.array(colour) * cover
    assert np.abs(got - image).max() <= 3


def test_picture_layers_fills_and_box():
    zone = Zone(net="GND", layers=["F.Cu"], polygon=SQUARE, filled={"F.Cu": [SQUARE]})
    f = field(
        pads=[pad(20, 25, "A"), pad(30, 25, "B", number="2", layers=["B.Cu"])], zones=[zone]
    )
    box = (10, 20, 50, 45)

    def spot(x, y, **kw):
        image = pixels(picture(f, 400, box, **kw)[0])
        return tuple(image[round((y - 20) * 10), round((x - 10) * 10)].tolist())

    assert spot(20, 25) == COPPER and spot(30, 25) == FAR and spot(40, 40) == (0, 0, 0)
    assert spot(40, 40, fills=True) == COPPER
    assert spot(30, 25, layers=["B.Cu"]) == COPPER and spot(20, 25, layers=["B.Cu"]) == (0, 0, 0)
    assert spot(20, 25, layers=["B.Cu", "F.Cu"]) == FAR
    assert spot(20, 25, layers=[]) == (0, 0, 0)


@pytest.mark.parametrize(
    "box", [(0, 0, 0, 5), (5, 0, 0, 5), (0, 0, float("nan"), 5), (0, 0, float("inf"), 5)]
)
def test_picture_refuses_a_bad_box(box):
    with pytest.raises(ValueError, match="box"):
        picture(field(), 100, box)


def test_picture_of_an_empty_or_long_board_stays_small():
    assert (pixels(picture(field(outline=[]), 50)[0]) == 0).all()
    high, wide, _ = pixels(picture(field(), 100, (0, 0, 1, 900))[0]).shape
    assert high <= 200 and wide >= 1
    with pytest.raises(ValueError, match="layer"):
        picture(field(), 100, layers=["F.Silk"])


def test_program_lists_every_shape():
    zone = Zone(net="GND", layers=["F.Cu"], polygon=OUTLINE[0])
    f = field(
        pads=[
            pad(5, 4, "B", "R10", "1"),
            pad(3.1, 4, "A\nB", "R2", "10", w=1.2, rotation=90),
            pad(9, 4, "A", "R2", "9", shape="circle", h=1, layers=["*.Cu"], drill=0.5),
            pad(1, 1, None, "H1", "", w=2, h=2, shape="circle", drill=2, plated=False),
        ],
        tracks=[Track(net="A", x1=1, y1=2, x2=3, y2=4, width=0.25, layer="B.Cu")],
        vias=[Via(net="GND", x=7, y=8, size=0.6, drill=0.3, layers=["F.Cu", "B.Cu"])],
        zones=[zone],
    )
    lines = program(f).lines
    assert [line.text for line in lines] == [
        "board  polygon((10, 20), (50, 20), (50, 45), (10, 45))",
        "H1  hole circle(1) at (1, 1)",
        "R2.9  circle(0.5) at (9, 4)  A",
        "R2.10  rect(1.2, 0.6) at (3.1, 4) rotated 90  A B",
        "R2.9  hole circle(0.25) at (9, 4)  A",
        "R10.1  rect(1, 0.6) at (5, 4)  B",
        "track  capsule((1, 2), (3, 4), 0.25)  A",
        "via  circle(0.3) at (7, 8) hole circle(0.15)  GND",
        "zone without fill  polygon((10, 20), (50, 20), (50, 45), (10, 45))  GND",
    ]
    assert (lines[2].ref, lines[2].pin, lines[2].net) == ("R2", "9", "A")
    assert lines[2].layers == ["F.Cu", "B.Cu"] and lines[6].layers == ["B.Cu"]
