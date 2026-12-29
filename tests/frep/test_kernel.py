import json
import math

import numpy as np
import pytest

from freppy.frep import (
    Capsule,
    Circle,
    Difference,
    Intersection,
    Mirror,
    Offset,
    Polygon,
    Rect,
    Rotate,
    Tag,
    Translate,
    Union,
    contours,
    from_dict,
    from_json,
    meet,
    pose_gradient,
)
from freppy.frep.boxes import Boxes, close_pairs, gap

L_SHAPE = ((0, 0), (6, 0), (6, 2), (2, 2), (2, 5), (0, 5))


def random_primitive(rng):
    x, y = rng.uniform(-4, 4, 2)
    kind = rng.integers(4)
    if kind == 0:
        return Circle(x, y, rng.uniform(0.2, 2))
    if kind == 1:
        w, h = rng.uniform(0.3, 4, 2)
        return Rect(x, y, w, h, rng.uniform(-180, 180), rng.uniform(0, 1) * min(w, h) / 2)
    if kind == 2:
        return Capsule(x, y, *rng.uniform(-4, 4, 2), rng.uniform(0.1, 1.5))
    return Translate(Rotate(Polygon((L_SHAPE,)), rng.uniform(-180, 180)), x, y)


def random_tree(rng, depth=3):
    if depth == 0 or rng.random() < 0.2:
        return random_primitive(rng)
    a, b = random_tree(rng, depth - 1), random_tree(rng, depth - 1)
    return [
        lambda: Union((a, b)),
        lambda: Intersection((a, b)),
        lambda: Difference(a, b),
        lambda: Offset(a, rng.uniform(-0.3, 0.6)),
        lambda: Translate(a, *rng.uniform(-2, 2, 2)),
        lambda: Rotate(Union((a, b)), rng.uniform(-180, 180), *rng.uniform(-1, 1, 2)),
        lambda: Mirror(a, "xy"[rng.integers(2)], rng.uniform(-1, 1)),
    ][rng.integers(7)]()


def inside(node, x, y):
    """Membership computed without any distance field."""
    if isinstance(node, Circle):
        return (x - node.x) ** 2 + (y - node.y) ** 2 < node.radius**2
    if isinstance(node, Rect):
        t = math.radians(node.angle)
        dx, dy = x - node.x, y - node.y
        px, py = abs(dx * math.cos(t) + dy * math.sin(t)), abs(dy * math.cos(t) - dx * math.sin(t))
        a, b, r = node.width / 2, node.height / 2, node.radius
        if px > a - r and py > b - r:
            return (px - a + r) ** 2 + (py - b + r) ** 2 < r * r
        return (px < a) & (py < b)
    if isinstance(node, Capsule):
        ts = np.linspace(0, 1, 4001)
        d = np.hypot(node.x1 + ts * (node.x2 - node.x1) - x, node.y1 + ts * (node.y2 - node.y1) - y)
        return d.min() < node.width / 2
    if isinstance(node, Polygon):
        total = 0.0
        for loop in node.loops:
            angles = [math.atan2(b - y, a - x) for a, b in loop]
            for s, e in zip(angles, angles[1:] + angles[:1], strict=True):
                total += (e - s + math.pi) % (2 * math.pi) - math.pi
        return abs(total) > math.pi
    if isinstance(node, Union):
        return any(inside(c, x, y) for c in node.children)
    if isinstance(node, Intersection):
        return all(inside(c, x, y) for c in node.children)
    if isinstance(node, Difference):
        return inside(node.base, x, y) and not inside(node.cut, x, y)
    if isinstance(node, Translate):
        return inside(node.child, x - node.dx, y - node.dy)
    if isinstance(node, Rotate):
        t = math.radians(node.angle)
        dx, dy = x - node.cx, y - node.cy
        return inside(
            node.child,
            node.cx + dx * math.cos(t) + dy * math.sin(t),
            node.cy + dy * math.cos(t) - dx * math.sin(t),
        )
    if isinstance(node, Mirror):
        if node.axis == "x":
            return inside(node.child, 2 * node.at - x, y)
        return inside(node.child, x, 2 * node.at - y)
    raise TypeError(node)


def without_offsets(node):
    if isinstance(node, Offset):
        return False
    kids = list(getattr(node, "children", ()))
    kids += [getattr(node, k) for k in ("child", "base", "cut") if hasattr(node, k)]
    return all(without_offsets(k) for k in kids)


@pytest.mark.parametrize("seed", range(40))
def test_sign_matches_membership(seed):
    rng = np.random.default_rng(seed)
    node = random_tree(rng)
    while not without_offsets(node):
        node = random_tree(rng)
    x, y = rng.uniform(-8, 8, (2, 150))
    d = node.distance(x, y)
    for px, py, v in zip(x, y, d, strict=True):
        if abs(v) > 1e-3:
            assert inside(node, px, py) == (v < 0)


@pytest.mark.parametrize("seed", range(40))
def test_distance_is_lipschitz(seed):
    rng = np.random.default_rng(seed)
    node = random_tree(rng)
    p, q = rng.uniform(-9, 9, (2, 2, 3000))
    q = p + (q - p) * rng.uniform(0, 1, 3000) ** 4
    change = np.abs(node.distance(*p) - node.distance(*q))
    assert np.all(change <= np.hypot(*(p - q)) + 1e-9)


@pytest.mark.parametrize("seed", range(30))
def test_primitive_distance_matches_dense_boundary(seed):
    rng = np.random.default_rng(seed)
    node = random_primitive(rng)
    assert node.exact_inside and node.exact_outside
    # Independent boundary: bisect the membership test along rays from an interior seed.
    pts = np.concatenate([c for c in contours(node, 0.02)])
    for p in pts[:: max(1, len(pts) // 25)]:
        normal = np.array(node.gradient(*p)[1:])
        assert not inside(node, *(p + 1e-4 * normal))
        assert inside(node, *(p - 1e-4 * normal))
    x, y = rng.uniform(-8, 8, (2, 60))
    brute = np.min(np.hypot(pts[:, 0, None] - x, pts[:, 1, None] - y), axis=0)
    assert np.abs(np.abs(node.distance(x, y)) - brute).max() < 0.021


def test_exactness_flags():
    a, b = Rect(0, 0, 4, 4), Rect(3, 3, 4, 4)
    union, both, cut = Union((a, b)), Intersection((a, b)), Difference(a, b)
    assert (union.exact_outside, union.exact_inside) == (True, False)
    assert (both.exact_outside, both.exact_inside) == (False, True)
    assert (cut.exact_outside, cut.exact_inside) == (False, True)
    # Intersection is the square (1, 1)-(2, 2); the field understates its corner distance.
    assert both.distance(3, 0) == pytest.approx(1)
    assert Offset(a, 1).exact_outside and Offset(a, 1).exact_inside
    assert not Offset(a, -1).exact_outside
    assert Offset(Rect(0, 0, 4, 4, radius=1), -0.5).exact_outside


@pytest.mark.parametrize("seed", range(40))
def test_gradient_matches_finite_difference(seed):
    rng = np.random.default_rng(seed)
    node = random_tree(rng)
    x, y = rng.uniform(-8, 8, (2, 400))
    d, gx, gy = node.gradient(x, y)
    assert np.allclose(d, node.distance(x, y))
    h = 1e-6
    fx = (node.distance(x + h, y) - node.distance(x - h, y)) / (2 * h)
    fy = (node.distance(x, y + h) - node.distance(x, y - h)) / (2 * h)
    # Fields have creases, where the two one-sided slopes differ; they are measure zero.
    good = np.hypot(fx - gx, fy - gy) < 1e-4
    assert good.mean() > 0.99
    assert np.all(np.hypot(gx, gy) < 1 + 1e-9)


@pytest.mark.parametrize("seed", range(20))
def test_pose_gradient_matches_finite_difference(seed):
    rng = np.random.default_rng(seed)
    node = random_primitive(rng)
    x, y = rng.uniform(-8, 8, (2, 200))
    pose = np.array([*rng.uniform(-3, 3, 2), rng.uniform(-3, 3)])

    def value(p):
        return Translate(Rotate(node, math.degrees(p[2])), p[0], p[1]).distance(x, y)

    d, *slopes = pose_gradient(node, x, y, pose[0], pose[1], math.degrees(pose[2]))
    assert np.allclose(d, value(pose))
    for i, slope in enumerate(slopes):
        step = np.eye(3)[i] * 1e-6
        numeric = (value(pose + step) - value(pose - step)) / 2e-6
        assert (np.abs(numeric - slope) < 1e-3).mean() > 0.98


@pytest.mark.parametrize("seed", range(10))
def test_culled_union_matches_brute_force(seed):
    rng = np.random.default_rng(seed)
    parts = tuple(Translate(random_primitive(rng), *rng.uniform(-40, 40, 2)) for _ in range(300))
    x, y = rng.uniform(-50, 50, (2, 20000))
    brute = np.stack([p.distance(x, y) for p in parts])
    d, who = Union(parts).owner(x, y)
    assert np.allclose(d, brute.min(axis=0))
    assert np.allclose(brute[who, np.arange(len(x))], d)


@pytest.mark.parametrize("seed", range(30))
def test_bounds_contain_shape(seed):
    rng = np.random.default_rng(seed)
    node = random_tree(rng)
    x0, y0, x1, y1 = node.bounds()
    x, y = rng.uniform(-14, 14, (2, 20000))
    m = node.distance(x, y) < 0
    assert np.all((x[m] >= x0) & (x[m] <= x1) & (y[m] >= y0) & (y[m] <= y1))


def test_tags_survive_nesting():
    vcc = Union(
        (Circle(0, 0, 1, tag=Tag(net="VCC", ref="R1", pin="1")), Capsule(0, 0, 5, 0, 0.5)),
        tag=Tag(net="VCC"),
    )
    gnd = Circle(9, 0, 1, tag=Tag(net="GND"))
    tree = Rotate(Union((vcc, gnd)), 90)
    _, who = tree.owner([0, 0, 0], [0, 4, 9])
    tags = [tree.leaves[i].tag for i in who]
    assert [t.net for t in tags] == ["VCC", "VCC", "GND"]
    assert tags[0].ref == "R1"


def test_moving_a_union_of_one_box_is_still_a_box():
    inner = Union((Rect(1, 0, 2, 1),), tag=Tag(net="A"))
    (leaf,) = Translate(Rotate(inner, 90), 5, 5).leaves
    assert leaf.box() is not None
    assert leaf.tag.net == "A"


@pytest.mark.parametrize("seed", range(20))
def test_json_round_trip(seed):
    rng = np.random.default_rng(seed)
    node = Union((random_tree(rng), random_tree(rng)), tag=Tag(net="A", pin="3"))
    again = from_json(node.to_json())
    assert again == node
    x, y = rng.uniform(-8, 8, (2, 50))
    assert np.array_equal(again.distance(x, y), node.distance(x, y))


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "__import__"},
        {"kind": ["circle"]},
        {"kind": "circle", "x": 0, "y": 0},
        {"kind": "circle", "x": "0", "y": 0, "radius": 1},
        {"kind": "circle", "x": 0, "y": 0, "radius": float("nan")},
        {"kind": "circle", "x": 0, "y": 0, "radius": 1, "_forest": 1},
        {"kind": "circle", "x": 0, "y": 0, "radius": 1, "tag": {"net": 4}},
        {"kind": "union", "children": []},
        {"kind": "union", "children": "circle"},
        {"kind": "polygon", "loops": [[[0, 0], [1, 1]]]},
        {"kind": "polygon", "loops": 7},
        {"kind": "offset", "child": 3, "amount": 1},
        [],
    ],
)
def test_bad_json_is_rejected(bad):
    with pytest.raises(ValueError):
        from_dict(bad)


def test_deep_json_is_rejected():
    node = {"kind": "circle", "x": 0, "y": 0, "radius": 1}
    for _ in range(500):
        node = {"kind": "offset", "child": node, "amount": 0.1}
    with pytest.raises(ValueError):
        from_dict(node)
    with pytest.raises(ValueError):
        from_json('{"kind":"offset","amount":0,"child":' * 100_000)
    assert json.loads(Circle(0, 0, 1).to_json())["kind"] == "circle"


def brute_gap(a, b, n=700):
    pa = np.concatenate(contours(a, 0.03))
    pb = np.concatenate(contours(b, 0.03))
    pa, pb = pa[:: max(1, len(pa) // n)], pb[:: max(1, len(pb) // n)]
    return np.hypot(pa[:, None, 0] - pb[:, 0], pa[:, None, 1] - pb[:, 1]).min()


@pytest.mark.parametrize("seed", range(60))
def test_meeting_is_the_gap(seed):
    rng = np.random.default_rng(seed)
    a = random_primitive(rng)
    b = Translate(random_primitive(rng), *rng.uniform(-7, 7, 2))
    m = meet(a, b)
    assert m.exact
    xs, ys = np.meshgrid(np.linspace(-14, 14, 561), np.linspace(-14, 14, 561))
    grid = (a.distance(xs, ys) + b.distance(xs, ys)).min()
    if m.value > 0:
        assert m.value <= grid + 1e-9
        assert grid - m.value < 0.075
        assert m.value == pytest.approx(brute_gap(a, b), abs=0.05)
        assert a.distance(m.x, m.y) == pytest.approx(m.value / 2, abs=1e-6)
        assert b.distance(m.x, m.y) == pytest.approx(m.value / 2, abs=1e-6)
    else:
        assert grid < 0.075


def test_numeric_meeting_for_trees():
    ring = Difference(Circle(0, 0, 5), Circle(0, 0, 4))
    m = meet(ring, Circle(0, 0, 1))
    assert not m.exact
    assert m.value == pytest.approx(3, abs=1e-3)


@pytest.mark.parametrize("seed", range(5))
def test_gap_gradient_matches_finite_difference(seed):
    rng = np.random.default_rng(seed)

    def make(p):
        t = p[2]
        return Boxes(p[0], p[1], np.cos(t), np.sin(t), *size)

    n = 400
    size = rng.uniform(0, 2, (3, n)) * np.array([[1], [1], [0.3]])
    one, two = make(rng.uniform(-3, 3, (3, n))), None
    pose = rng.uniform(-3, 3, (3, n))
    size = rng.uniform(0, 2, (3, n)) * np.array([[1], [1], [0.3]])
    two = make(pose)
    g = gap(one, two)
    spin = g.ny * (g.x - pose[0]) - g.nx * (g.y - pose[1])
    for i, slope in enumerate((g.nx, g.ny, spin)):
        step = np.zeros((3, 1))
        step[i] = 1e-6
        numeric = (gap(one, make(pose + step)).value - gap(one, make(pose - step)).value) / 2e-6
        assert (np.abs(numeric - slope) < 1e-3).mean() > 0.97


def test_close_pairs_matches_brute_force():
    rng = np.random.default_rng(1)
    low = rng.uniform(0, 20, (200, 2))
    b = np.hstack([low, low + rng.uniform(0, 3, (200, 2))])
    near = np.all(
        (b[:, None, :2] <= b[None, :, 2:] + 0.5) & (b[None, :, :2] <= b[:, None, 2:] + 0.5), -1
    )
    expect = {(i, j) for i, j in np.argwhere(near) if i < j}
    i, j = close_pairs(b, 0.5)
    assert {tuple(sorted(p)) for p in zip(i.tolist(), j.tolist(), strict=True)} == expect
    assert len(i) == len(expect)
    i, j = close_pairs(b[:80], 0.5, b[80:])
    assert set(zip(i.tolist(), j.tolist(), strict=True)) == {
        (i, j - 80) for i, j in expect if i < 80 <= j
    }


def test_contours_of_circle_and_ring():
    (loop,) = contours(Circle(1, 2, 3), 0.1)
    assert np.allclose(np.hypot(loop[:, 0] - 1, loop[:, 1] - 2), 3, atol=1e-6)
    (grown,) = contours(Circle(1, 2, 3), 0.1, level=0.5)
    assert np.allclose(np.hypot(grown[:, 0] - 1, grown[:, 1] - 2), 3.5, atol=1e-6)

    def area(p):
        q = np.roll(p, -1, axis=0)
        return np.sum(p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1]) / 2

    ring = contours(Difference(Circle(0, 0, 5), Circle(0, 0, 4)), 0.1)
    assert sorted(np.sign(area(p)) for p in ring) == [-1, 1]
    assert abs(sum(area(p) for p in ring)) == pytest.approx(9 * math.pi, rel=1e-3)
