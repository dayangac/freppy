from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from .board import Sampled

# Corner bits: 1 top left, 2 top right, 4 bottom right, 8 bottom left. Sides: 0 top, 1 right,
# 2 bottom, 3 left. Each pair runs with the low side of the level on the right hand on a y-up plane.
_PAIRS = {
    1: [(0, 3)], 2: [(1, 0)], 3: [(1, 3)], 4: [(2, 1)], 6: [(2, 0)], 7: [(2, 3)],
    8: [(3, 2)], 9: [(0, 2)], 11: [(1, 2)], 12: [(3, 1)], 13: [(0, 1)], 14: [(3, 0)],
}  # fmt: skip
_SADDLE = {
    (5, True): [(0, 1), (2, 3)], (5, False): [(0, 3), (2, 1)],
    (10, True): [(3, 0), (1, 2)], (10, False): [(1, 0), (3, 2)],
}  # fmt: skip


def loops(field: Sampled, level: float) -> list[np.ndarray]:
    """Closed lines where the distance to copper is `level`, as (n, 2) board points without a
    repeated end. Copper lies on the right hand of the way on the machine, unless mirrored."""
    v = np.pad(field.near.astype(float) - level, 1, constant_values=1e-6)
    high, wide = v.shape
    low = v < 0
    code = low[:-1, :-1] * 1 + low[:-1, 1:] * 2 + low[1:, 1:] * 4 + low[1:, :-1] * 8
    rows, cols = np.nonzero((code > 0) & (code < 15))
    kinds = code[rows, cols]
    size = high * wide
    at = rows * wide + cols
    sides = np.stack([at, size + at + 1, at + wide, size + at])
    centre = v[rows, cols] + v[rows, cols + 1] + v[rows + 1, cols] + v[rows + 1, cols + 1] < 0
    follow: dict[int, int] = {}

    def add(mask, pairs) -> None:
        for a, b in pairs:
            follow.update(zip(sides[a][mask].tolist(), sides[b][mask].tolist(), strict=True))

    for kind, pairs in _PAIRS.items():
        add(kinds == kind, pairs)
    for (kind, full), pairs in _SADDLE.items():
        add((kinds == kind) & (centre == full), pairs)
    found = []
    while follow:
        start, to = follow.popitem()
        line = [start]
        while to != start:
            line.append(to)
            to = follow.pop(to)
        found.append(_edges(np.array(line), v, size, wide, field))
    return found


def _edges(ids, v, size, wide, field) -> np.ndarray:
    upright = ids >= size
    r, c = np.divmod(np.where(upright, ids - size, ids), wide)
    a, b = v[r, c], v[r + upright, c + ~upright]
    t = a / (a - b)
    x = c - 1 + np.where(upright, 0, t)
    y = r - 1 + np.where(upright, t, 0)
    return np.column_stack([field.x + x * field.step, field.y + y * field.step])


@dataclass(frozen=True)
class Middle:
    """A piece of the line that is equally far from two conductors."""

    points: np.ndarray
    room: np.ndarray
    pair: tuple[int, int]


def middles(field: Sampled, low: float, high: float) -> list[Middle]:
    """The middle lines between conductors where the distance to both is from `low` to `high`."""
    who, near, other = field.who, field.near, field.other
    wide = who.shape[1]
    size = who.size
    parts = []
    for down in (False, True):
        one = (slice(None, -1), slice(None)) if down else (slice(None), slice(None, -1))
        two = (slice(1, None), slice(None)) if down else (slice(None), slice(1, None))
        r, c = np.nonzero(who[one] != who[two])
        q = (r + 1, c) if down else (r, c + 1)
        lead_a = (other[r, c] - near[r, c]).astype(float)
        lead_b = (other[q] - near[q]).astype(float)
        t = np.divide(lead_a, lead_a + lead_b, out=np.full(len(r), 0.5), where=lead_a + lead_b > 0)
        room = near[r, c] + t * (other[q] - near[r, c])
        x, y = (c, r + t) if down else (c + t, r)
        parts.append((r * wide + c + down * size, x, y, room, who[r, c], who[q]))
    ids, x, y, room, a, b = (np.concatenate(p) for p in zip(*parts, strict=True))
    keep = np.isfinite(room) & (room >= low) & (room <= high)
    spot = {
        int(i): (float(px), float(py), float(m), (min(p, q), max(p, q)))
        for i, px, py, m, p, q in zip(
            ids[keep], x[keep], y[keep], room[keep], a[keep].tolist(), b[keep].tolist(), strict=True
        )
    }
    cells = defaultdict(list)
    for i in spot:
        down, at = divmod(i, size)
        r, c = divmod(at, wide)
        cells[r, c].append(i)
        cells[(r, c - 1) if down else (r - 1, c)].append(i)
    links = defaultdict(list)
    for (r, c), found in cells.items():
        if len(found) == 2:
            links[found[0]].append(found[1])
            links[found[1]].append(found[0])
        elif len(found) > 2:
            hub = -1 - (r * wide + c)
            x_, y_, room_ = (sum(spot[i][k] for i in found) / len(found) for k in range(3))
            spot[hub] = (x_, y_, room_, spot[found[0]][3])
            for i in found:
                links[hub].append(i)
                links[i].append(hub)
    done, out = set(), []

    def walk(start: int, to: int) -> list[int]:
        line = [start, to]
        done.add((min(start, to), max(start, to)))
        while len(links[line[-1]]) == 2 and spot[line[-1]][3] == spot[line[-2]][3]:
            step = next((n for n in links[line[-1]] if n != line[-2]), None)
            if step is None or (min(line[-1], step), max(line[-1], step)) in done:
                break
            done.add((min(line[-1], step), max(line[-1], step)))
            line.append(step)
        return line

    ends = [i for i in links if len(links[i]) != 2]
    for start in [*ends, *list(links)]:
        for to in links[start]:
            if (min(start, to), max(start, to)) not in done:
                line = walk(start, to)
                table = np.array([spot[i][:3] for i in line])
                out.append(
                    Middle(
                        np.column_stack(
                            [field.x + table[:, 0] * field.step, field.y + table[:, 1] * field.step]
                        ),
                        table[:, 2],
                        spot[line[len(line) // 2]][3],
                    )
                )
    out += [
        Middle(
            np.array([[field.x + spot[i][0] * field.step, field.y + spot[i][1] * field.step]]),
            np.array([spot[i][2]]),
            spot[i][3],
        )
        for i in spot
        if i not in links
    ]
    return out


def thin(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Fewer points; no dropped one was farther than `tolerance` from the new line."""
    if len(points) < 3:
        return points
    keep = np.zeros(len(points), bool)
    keep[[0, -1]] = True
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        p, q, mid = points[a, :2], points[b, :2], points[a + 1 : b, :2]
        d = q - p
        size = float(d @ d)
        t = np.clip((mid - p) @ d / size, 0, 1)[:, None] if size else np.zeros((len(mid), 1))
        away = np.hypot(*(mid - p - t * d).T)
        k = int(np.argmax(away))
        if away[k] > tolerance:
            keep[a + 1 + k] = True
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return points[keep]


def close(points: np.ndarray, tolerance: float) -> np.ndarray:
    """A loop thinned in two halves, with its start repeated at the end."""
    far = int(np.argmax(np.hypot(*(points[:, :2] - points[0, :2]).T)))
    if far == 0:
        return np.vstack([points[:1], points[:1]])
    whole = np.vstack([points, points[:1]])
    return np.vstack([thin(whole[: far + 1], tolerance)[:-1], thin(whole[far:], tolerance)])
