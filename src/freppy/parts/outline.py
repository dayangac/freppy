from __future__ import annotations

import math
from itertools import pairwise

Point = tuple[float, float]
Loop = list[Point]

ARC_ERROR = 0.0005


def _round(x: float, y: float) -> Point:
    return round(x, 6) + 0.0, round(y, 6) + 0.0


def turn(x: float, y: float, degrees: float) -> Point:
    """Counter-clockwise on screen, with y pointing down."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return x * c + y * s, y * c - x * s


def sweep_points(centre: Point, radius: float, first: float, sweep: float) -> Loop:
    """Points on an arc, chords within ARC_ERROR of it. Angles in radians."""
    step = 2 * math.acos(max(1 - ARC_ERROR / radius, 0.5)) if radius > 0 else math.pi
    n = max(2, math.ceil(abs(sweep) / step))
    return [
        _round(
            centre[0] + radius * math.cos(first + sweep * i / n),
            centre[1] + radius * math.sin(first + sweep * i / n),
        )
        for i in range(n + 1)
    ]


def circle(centre: Point, radius: float) -> Loop:
    return sweep_points(centre, radius, 0, math.tau)[:-1]


def capsule(a: Point, b: Point, width: float) -> Loop:
    if math.dist(a, b) < 1e-9:
        return circle(a, width / 2)
    along = math.atan2(b[1] - a[1], b[0] - a[0])
    r = width / 2
    return [
        *sweep_points(b, r, along - math.pi / 2, math.pi),
        *sweep_points(a, r, along + math.pi / 2, math.pi),
    ]


def rounded_rect(width: float, height: float, radius: float) -> Loop:
    w, h = width / 2, height / 2
    if radius <= 0:
        return [_round(*p) for p in ((-w, -h), (w, -h), (w, h), (-w, h))]
    r = min(radius, w, h)
    corners = [(w - r, -h + r), (w - r, h - r), (-w + r, h - r), (-w + r, -h + r)]
    points: Loop = []
    for i, centre in enumerate(corners):
        points += sweep_points(centre, r, (i - 1) * math.pi / 2, math.pi / 2)
    return points


def chamfered_rect(
    width: float, height: float, radius: float, chamfer: float, corners: set[str]
) -> Loop:
    w, h = width / 2, height / 2
    signs = {
        "top_left": (-1, -1),
        "top_right": (1, -1),
        "bottom_right": (1, 1),
        "bottom_left": (-1, 1),
    }
    points: Loop = []
    for i, (name, (sx, sy)) in enumerate(signs.items()):
        if name in corners and chamfer > 0:
            cut = [(sx * w, sy * (h - chamfer)), (sx * (w - chamfer), sy * h)]
            points += [_round(*p) for p in (cut if sx * sy > 0 else cut[::-1])]
        elif radius > 0 and name not in corners:
            centre = (sx * (w - radius), sy * (h - radius))
            points += sweep_points(centre, radius, math.pi + i * math.pi / 2, math.pi / 2)
        else:
            points.append(_round(sx * w, sy * h))
    return points


def trapezoid(width: float, height: float, dx: float, dy: float) -> Loop:
    w, h, tx, ty = width / 2, height / 2, dx / 2, dy / 2
    return [
        _round(*p)
        for p in (
            (-w - ty, h + tx),
            (w + ty, h - tx),
            (w - ty, -h + tx),
            (-w + ty, -h - tx),
        )
    ]


def arc_through(start: Point, mid: Point, end: Point) -> tuple[Point, float, float, float] | None:
    """Centre, radius, first angle and sweep, or None when the points are in line."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    det = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(det) < 1e-9:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ox = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / det
    oy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / det
    first = math.atan2(ay - oy, ax - ox)
    to_mid = (math.atan2(by - oy, bx - ox) - first) % math.tau
    sweep = (math.atan2(cy - oy, cx - ox) - first) % math.tau
    if to_mid > sweep:
        sweep -= math.tau
    return (ox, oy), math.hypot(ax - ox, ay - oy), first, sweep


def arc_points(start: Point, mid: Point, end: Point) -> Loop:
    found = arc_through(start, mid, end)
    return sweep_points(*found) if found else [start, end]


def bezier(p: Loop, steps: int = 32) -> Loop:
    out = []
    for i in range(steps + 1):
        t = i / steps
        k = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3)
        out.append(_round(*(sum(w * q[a] for w, q in zip(k, p, strict=True)) for a in (0, 1))))
    return out


def stroke(points: Loop, width: float) -> list[Loop]:
    """A path drawn with a round pen, as overlapping capsules."""
    return [capsule(a, b, width) for a, b in pairwise(points)]


def ring(centre: Point, radius: float, width: float) -> list[Loop]:
    """An unfilled circle as two overlapping half rings, so no loop needs a hole."""
    inner, outer = radius - width / 2, radius + width / 2
    if inner <= 0:
        return [circle(centre, outer)]
    halves = []
    for first in (0.0, math.pi):
        halves.append(
            sweep_points(centre, outer, first - 0.1, math.pi + 0.2)
            + sweep_points(centre, inner, first + math.pi + 0.1, -math.pi - 0.2)
        )
    return halves


def area(loop: Loop) -> float:
    pairs = zip(loop, loop[1:] + loop[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


def hull(points: Loop) -> Loop:
    unique = sorted(set(points))
    if len(unique) < 3:
        return unique

    def half(items: Loop) -> Loop:
        chain: Loop = []
        for p in items:
            while len(chain) > 1:
                (ax, ay), (bx, by) = chain[-2:]
                if (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax) > 0:
                    break
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return half(unique) + half(unique[::-1])


def box(points: Loop) -> tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)
