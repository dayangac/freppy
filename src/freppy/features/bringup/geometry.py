from __future__ import annotations

import math
from collections import defaultdict

from ...checks import names
from ...models import Board, Design, Pad

Point = tuple[float, float]
# Wider gaps are rarely bridged by solder.
BRIDGE_MM = 1.0


def loops_of(pad: Pad) -> list[list[Point]]:
    """The copper as closed lines in board coordinates. Curves become short pieces."""
    if pad.polygons:
        own = pad.polygons
    else:
        w, h = pad.width / 2, pad.height / 2
        if pad.corner:
            r = min(pad.corner, w, h)
        elif pad.shape in {"circle", "oval", "pill", "circular_hole_with_rect_pad"}:
            r = min(w, h)
        else:
            r = 0.0
        if r <= 0:
            own = [[(-w, -h), (w, -h), (w, h), (-w, h)]]
        else:
            ring = []
            for cx, cy, start in (
                (w - r, h - r, 0),
                (r - w, h - r, 90),
                (r - w, r - h, 180),
                (w - r, r - h, 270),
            ):
                for i in range(7):
                    a = math.radians(start + 15 * i)
                    ring.append((cx + r * math.cos(a), cy + r * math.sin(a)))
            own = [ring]
    a = math.radians(pad.rotation)
    cos, sin = math.cos(a), math.sin(a)
    return [
        [(pad.x + x * cos + y * sin, pad.y - x * sin + y * cos) for x, y in loop] for loop in own
    ]


def _point_line(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    long = dx * dx + dy * dy
    t = 0.0 if not long else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / long))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def gap(a: Pad, b: Pad) -> float:
    """Distance between the edges of two pads that do not overlap."""
    best = math.inf
    for one in loops_of(a):
        for two in loops_of(b):
            for p, q in ((one, two), (two, one)):
                for i, start in enumerate(q):
                    end = q[(i + 1) % len(q)]
                    best = min(best, *(_point_line(x, start, end) for x in p))
    return best


def on_copper(pad: Pad) -> bool:
    return any(layer.endswith(".Cu") or layer in {"top", "bottom"} for layer in pad.layers)


def side_of(pad: Pad) -> str | None:
    front = any(x in {"F.Cu", "*.Cu", "top"} for x in pad.layers)
    back = any(x in {"B.Cu", "*.Cu", "bottom"} for x in pad.layers)
    return "both" if front and back else "top" if front else "bottom" if back else None


def pads_by_part(board: Board | None) -> dict[str, list[Pad]]:
    found: dict[str, list[Pad]] = defaultdict(list)
    for pad in board.pads if board else []:
        if on_copper(pad):
            found[pad.ref].append(pad)
    return found


def where(dx: float, dy: float, wide: float, tall: float, side: str | None) -> str:
    """A direction in words, as seen when looking at that side of the board."""
    if side == "bottom":
        dx = -dx
    across = "" if abs(dx) <= 0.2 * max(wide, 0.01) else "right" if dx > 0 else "left"
    down = "" if abs(dy) <= 0.2 * max(tall, 0.01) else "bottom" if dy > 0 else "top"
    if not across and not down:
        across = "right" if dx > 0 else "left" if dx < 0 else ""
    return " ".join(x for x in (down, across) if x)


def corner_of(pads: list[Pad], number: str) -> tuple[str, str]:
    """Where one pad sits on its part, and from which side of the board that is meant."""
    mine = next((p for p in pads if p.number == number), None)
    if mine is None or len(pads) < 2:
        return "", ""
    xs, ys = [p.x for p in pads], [p.y for p in pads]
    side = side_of(mine) or "top"
    mid = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    said = where(mine.x - mid[0], mine.y - mid[1], max(xs) - min(xs), max(ys) - min(ys), side)
    return said, "bottom" if side == "bottom" else "top"


def turned(pads: list[Pad], number: str) -> str:
    said, side = corner_of(pads, number)
    return f"{said}, seen from the {side}" if said else ""


def bridges(design: Design, kinds: dict[str, str], dnp: set[str]) -> list[tuple[float, Pad, Pad]]:
    """The closest pads that carry different supplies, one pair for each two parts and nets.

    `kinds` gives the name of the supply or ground for every net that is one.
    """
    pads = [
        p
        for p in (design.board.pads if design.board else [])
        if on_copper(p) and p.net in kinds and p.ref not in dnp and not names.is_unconnected(p.net)
    ]
    # Solder does not bridge the two ends of a small part.
    small = {p.ref for p in design.parts if len(p.pins) == 2 and p.ref[:1] in "RCLDF"}
    reach = {id(p): _reach(p) for p in pads}
    pads.sort(key=lambda p: p.x - reach[id(p)])
    best: dict[tuple, tuple[float, Pad, Pad]] = {}
    for i, a in enumerate(pads):
        for b in pads[i + 1 :]:
            if b.x - reach[id(b)] > a.x + reach[id(a)] + BRIDGE_MM:
                break
            if a.net == b.net or not _share(a, b) or (a.ref == b.ref and a.ref in small):
                continue
            if math.dist((a.x, a.y), (b.x, b.y)) > reach[id(a)] + reach[id(b)] + BRIDGE_MM:
                continue
            found = gap(a, b)
            key = (*sorted({a.ref, b.ref}), *sorted((a.net or "", b.net or "")))
            if found <= BRIDGE_MM and (key not in best or found < best[key][0] - 1e-6):
                best[key] = (found, a, b)
    return sorted(best.values(), key=lambda x: (round(x[0], 3), x[1].ref, x[1].number))


def _reach(pad: Pad) -> float:
    return max(math.dist((pad.x, pad.y), q) for loop in loops_of(pad) for q in loop)


def _share(a: Pad, b: Pad) -> bool:
    one, two = side_of(a), side_of(b)
    return one == two or "both" in (one, two)
