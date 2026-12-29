from __future__ import annotations

import math

Point = tuple[float, float]

_ARC_STEP = math.radians(10)
_JOIN = 0.01


def r6(value: float) -> float:
    return round(value, 6) + 0.0


def rotate(x: float, y: float, degrees: float) -> Point:
    """Counter-clockwise on screen, with y pointing down."""
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return x * cos + y * sin, y * cos - x * sin


def place(x: float, y: float, origin: Point, degrees: float) -> Point:
    dx, dy = rotate(x, y, degrees)
    return r6(origin[0] + dx), r6(origin[1] + dy)


def arc(start: Point, mid: Point, end: Point, error: float = 0.0) -> list[Point]:
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    det = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(det) < 1e-9:
        return [start, end]
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ox = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / det
    oy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / det
    radius = math.hypot(ax - ox, ay - oy)
    first = math.atan2(ay - oy, ax - ox)
    to_mid = (math.atan2(by - oy, bx - ox) - first) % math.tau
    sweep = (math.atan2(cy - oy, cx - ox) - first) % math.tau
    if to_mid > sweep:
        sweep -= math.tau
    step = 2 * math.acos(max(1 - error / radius, 0.5)) if error else _ARC_STEP
    steps = max(2, math.ceil(abs(sweep) / step))
    middle = [
        (
            r6(ox + radius * math.cos(first + sweep * i / steps)),
            r6(oy + radius * math.sin(first + sweep * i / steps)),
        )
        for i in range(1, steps)
    ]
    return [start, *middle, end]


def bulge_arc(start: Point, end: Point, bulge: float) -> list[Point]:
    """DXF-style bulge: tangent of a quarter of the arc angle, positive is counter-clockwise (y up)."""
    if abs(bulge) < 1e-9:
        return [start, end]
    dx, dy = end[0] - start[0], end[1] - start[1]
    mid = (
        (start[0] + end[0]) / 2 + dy * bulge / 2,
        (start[1] + end[1]) / 2 - dx * bulge / 2,
    )
    return arc(start, mid, end)


def circle(center: Point, radius: float) -> list[Point]:
    return [
        (
            r6(center[0] + radius * math.cos(math.radians(a))),
            r6(center[1] + radius * math.sin(math.radians(a))),
        )
        for a in range(0, 360, 10)
    ]


def bezier(p: list[Point], steps: int = 16) -> list[Point]:
    points = []
    for i in range(steps + 1):
        t = i / steps
        weights = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3)
        points.append(
            (
                r6(sum(w * q[0] for w, q in zip(weights, p, strict=True))),
                r6(sum(w * q[1] for w, q in zip(weights, p, strict=True))),
            )
        )
    return points


def _inside(point: Point, loop: list[Point]) -> bool:
    x, y = point
    crossings = sum(
        (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1
        for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1], strict=True)
    )
    return crossings % 2 == 1


def _to_segment(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length if length else 0.0
    t = min(max(t, 0.0), 1.0)
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def _cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segment_gap(a: Point, b: Point, loop: list[Point]) -> float:
    """Distance from a segment to a filled polygon, 0 when they touch."""
    if _inside(a, loop) or _inside(b, loop):
        return 0.0
    best = math.inf
    for c, d in zip(loop, loop[1:] + loop[:1], strict=True):
        best = min(best, _side_gap(a, b, c, d))
        if not best:
            break
    return best


def polygons_within(one: list[Point], two: list[Point], limit: float) -> bool:
    """Whether two filled polygons come as near as `limit`; overlap is zero."""
    if not one or not two:
        return False
    ours, theirs = _sides(one, two, limit), _sides(two, one, limit)
    for a, b, x1, y1, x2, y2 in ours:
        for c, d, u1, v1, u2, v2 in theirs:
            if x1 - limit > u2 or u1 - limit > x2 or y1 - limit > v2 or v1 - limit > y2:
                continue
            if _side_gap(a, b, c, d) <= limit:
                return True
    # The outlines do not meet, so one corner tells whether one polygon lies in the other.
    return _inside(one[0], two) or _inside(two[0], one)


def _sides(loop: list[Point], other: list[Point], limit: float) -> list[tuple]:
    """The sides of a loop that come near the box around the other, each with its own box."""
    xs, ys = [p[0] for p in other], [p[1] for p in other]
    left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    found = []
    for a, b in zip(loop, loop[1:] + loop[:1], strict=True):
        x1, x2 = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
        y1, y2 = (a[1], b[1]) if a[1] < b[1] else (b[1], a[1])
        if (
            x1 - limit <= right
            and left - limit <= x2
            and y1 - limit <= bottom
            and top - limit <= y2
        ):
            found.append((a, b, x1, y1, x2, y2))
    return found


def _side_gap(a: Point, b: Point, c: Point, d: Point) -> float:
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.0
    return min(
        _to_segment(a, c, d), _to_segment(b, c, d), _to_segment(c, a, b), _to_segment(d, a, b)
    )


def cut_holes(outline: list[Point], holes: list[list[Point]]) -> list[Point]:
    """One polygon with the holes joined in by zero-width slits."""
    ring = list(outline)
    for hole in holes:
        if len(ring) < 3 or len(hole) < 3:
            continue
        i, j = min(
            ((i, j) for i in range(len(ring)) for j in range(len(hole))),
            key=lambda ij: math.dist(ring[ij[0]], hole[ij[1]]),
        )
        ring = ring[: i + 1] + hole[j:] + hole[: j + 1] + ring[i:]
    return ring


def _near(a: Point, b: Point) -> bool:
    return math.dist(a, b) <= _JOIN


def _area(polygon: list[Point]) -> float:
    pairs = zip(polygon, polygon[1:] + polygon[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2


def join_paths(paths: list[list[Point]]) -> list[list[Point]]:
    """Chain open paths into loops, biggest first. Loops do not repeat their first point."""
    loops: list[list[Point]] = []
    remaining = [list(p) for p in paths if len(p) > 1]
    while remaining:
        chain = remaining.pop(0)
        grown = True
        while grown and not (len(chain) > 2 and _near(chain[0], chain[-1])):
            grown = False
            for i, path in enumerate(remaining):
                if _near(chain[-1], path[0]):
                    chain += path[1:]
                elif _near(chain[-1], path[-1]):
                    chain += path[-2::-1]
                elif _near(chain[0], path[-1]):
                    chain = path[:-1] + chain
                elif _near(chain[0], path[0]):
                    chain = path[:0:-1] + chain
                else:
                    continue
                del remaining[i]
                grown = True
                break
        if len(chain) > 2 and _near(chain[0], chain[-1]):
            chain.pop()
        loops.append(chain)
    return sorted(loops, key=_area, reverse=True)
