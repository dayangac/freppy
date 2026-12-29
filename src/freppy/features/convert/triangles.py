from __future__ import annotations

Point = tuple[float, float]


def _turn(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _inside(p: Point, a: Point, b: Point, c: Point) -> bool:
    return _turn(a, b, p) >= 0 and _turn(b, c, p) >= 0 and _turn(c, a, p) >= 0


def triangles(loop: list[Point]) -> list[list[Point]]:
    """Cut a simple loop into convex pieces. Raises ValueError when it crosses itself."""
    points = [p for i, p in enumerate(loop) if p != loop[i - 1]]
    if (
        sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=True))
        < 0
    ):
        points.reverse()
    left, found = list(range(len(points))), []
    while len(left) > 3:
        for k in range(len(left)):
            i, j, n = left[k - 1], left[k], left[(k + 1) % len(left)]
            a, b, c = points[i], points[j], points[n]
            if _turn(a, b, c) <= 1e-12:
                if abs(_turn(a, b, c)) <= 1e-12:
                    del left[k]
                    break
                continue
            others = (points[m] for m in left if m not in (i, j, n))
            if any(p not in (a, b, c) and _inside(p, a, b, c) for p in others):
                continue
            found.append((i, j, n))
            del left[k]
            break
        else:
            raise ValueError("the loop crosses itself")
    if len(left) == 3 and _turn(*(points[i] for i in left)) > 1e-12:
        found.append(tuple(left))
    return _merged(points, found)


def _merged(points: list[Point], pieces: list[tuple[int, ...]]) -> list[list[Point]]:
    """Join neighbours while the result stays convex, which keeps the text short."""
    done: list[list[int]] = []
    for piece in pieces:
        for other in done:
            if joined := _join(points, other, list(piece)):
                other[:] = joined
                break
        else:
            done.append(list(piece))
    return [[points[i] for i in piece] for piece in done]


def _join(points: list[Point], a: list[int], b: list[int]) -> list[int] | None:
    for i in range(len(a)):
        p, q = a[i - 1], a[i]
        for k in range(len(b)):
            if (b[k - 1], b[k]) == (q, p):
                rest = b[k + 1 :] + b[: k - 1] if k else b[1:-1]
                both = a[:i] + rest + a[i:]
                n = len(both)
                if len(set(both)) == n and all(
                    _turn(points[both[m - 1]], points[both[m]], points[both[(m + 1) % n]]) > 0
                    for m in range(n)
                ):
                    return both
    return None


def _clip(piece: list[Point], x: float, side: int) -> list[Point]:
    out: list[Point] = []
    for a, b in zip(piece, piece[1:] + piece[:1], strict=True):
        if side * (a[0] - x) >= 0:
            out.append(a)
        if (a[0] - x) * (b[0] - x) < 0:
            out.append((x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0])))
    return out


def without_openings(loops: list[list[Point]], depth: int = 0) -> list[list[Point]]:
    """Even-odd loops cut into simple ones side by side. Raises ValueError when it gets too fine."""
    from .lands import merged, solid

    joined = solid(loops)
    if len(joined) == len(loops):
        return loops
    if depth > 6:
        raise ValueError("too many openings")
    # A cut through the middle of an opening leaves two shapes without it.
    inner = min(loops, key=lambda q: max(p[0] for p in q) - min(p[0] for p in q))
    x = (min(p[0] for p in inner) + max(p[0] for p in inner)) / 2
    pieces = [t for q in joined for t in triangles(q)]
    out = []
    for side in (-1, 1):
        half = [c for t in pieces if len(c := _clip(t, x, side)) > 2]
        out += without_openings(merged([(tuple(c),) for c in half]), depth + 1)
    return out
