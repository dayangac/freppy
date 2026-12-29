from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from ..models import Design, Outline

MAX_POINTS = 500
MAX_POINTS_FILE = 1_000_000
SMALLER = 0.8


class Impossible(ValueError):
    """A board edge or a layer count that nobody can make, whatever the circuit is."""


def crosses_itself(points: list[tuple[float, float]]) -> bool:
    """Whether two sides of a polygon meet anywhere but at the corner they share."""

    def turn(a, b, c) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def within(a, b, c) -> bool:
        return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and (
            min(a[1], b[1]) <= c[1] <= max(a[1], b[1])
        )

    sides = list(zip(points, [*points[1:], points[0]], strict=True))
    for i, (a, b) in enumerate(sides):
        if a == b:
            return True
        # The next side may only turn at the corner, not run back over this one.
        c = sides[(i + 1) % len(sides)][1]
        if turn(a, b, c) == 0 and (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0:
            return True
        for j in range(i + 2, len(sides) - (i == 0)):
            c, d = sides[j]
            t = turn(a, b, c), turn(a, b, d), turn(c, d, a), turn(c, d, b)
            if t[0] * t[1] < 0 and t[2] * t[3] < 0:
                return True
            touching = ((t[0], a, b, c), (t[1], a, b, d), (t[2], c, d, a), (t[3], c, d, b))
            if any(side == 0 and within(p, q, r) for side, p, q, r in touching):
                return True
    return False


def measured(design: Design) -> Outline | None:
    """The outer edge of a board as an outline that can be asked for again."""

    def area(ring) -> float:
        pairs = zip(ring, [*ring[1:], *ring[:1]], strict=True)
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2

    ring = max(design.board.outline if design.board else [], key=area, default=[])
    if len(ring) < 3 or not area(ring):
        return None
    xs, ys = zip(*ring, strict=True)
    width, height = round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)
    filled = area(ring) / (width * height)
    if abs(width - height) < 0.02 * width and abs(filled - math.pi / 4) < 0.02:
        return Outline(shape="circle", width=width)
    if filled > 0.9 or len(ring) > MAX_POINTS:
        return Outline(shape="rect", width=width, height=height)
    points = [(round(x - min(xs), 3), round(y - min(ys), 3)) for x, y in ring]
    return Outline(shape="polygon", points=points)


def extent(outline: Outline | None) -> tuple[float, float] | None:
    if outline is None or outline.shape == "fit":
        return None
    if outline.shape == "circle":
        return outline.width, outline.width
    if outline.shape == "rect":
        return outline.width, outline.height
    xs, ys = zip(*outline.points, strict=True)
    return max(xs) - min(xs), max(ys) - min(ys)


def reshape(asked: Outline | None, board: Outline | None, **changes: Any) -> Outline | None:
    """The outline after a change, or None without one. `asked` is the choice so far and `board`
    the edge that came of it; both fill in what the change leaves out."""
    given = {name: value for name, value in changes.items() if value is not None}
    if not given:
        return None
    now = asked or board or Outline()
    kept = {"corner": now.corner, "margin": now.margin}
    shape = given.get("shape")
    if shape is None:
        sized = "width" in given or "height" in given
        shape = "polygon" if "points" in given else now.shape
        if sized and shape in ("fit", "polygon"):
            shape = "rect"
    sizes = extent(now) or extent(board)
    if shape == "rect" and sizes:
        kept |= {"width": sizes[0], "height": sizes[1]}
    elif shape == "circle":
        if now.shape == "circle":
            kept["width"] = now.width
        elif sizes:
            # The circle around the old board has room for the same parts.
            kept["width"] = math.ceil(math.hypot(*sizes))
        if "height" in given:
            given.setdefault("width", given.pop("height"))
    elif shape == "polygon" and now.shape == "polygon":
        kept["points"] = now.points
    return Outline(**kept | given | {"shape": shape})


def smaller(asked: Outline | None, board: Outline | None, *, fitted: bool) -> Outline:
    """A fit, or 20% less per side for a board that was `fitted` or has a shape of its own."""
    now = asked or board or Outline()
    fitted = fitted or now.shape == "fit"
    if now.shape == "rect" and not fitted:
        return Outline(corner=now.corner, margin=now.margin)
    if now.shape == "polygon":
        points = [(round(x * SMALLER, 3), round(y * SMALLER, 3)) for x, y in now.points]
        return now.model_copy(update={"points": points})
    sizes = extent(now) or extent(board)
    if sizes is None:
        raise ValueError("there is no finished board whose size could be reduced")
    width, height = (round(side * SMALLER, 1) for side in sizes)
    if now.shape == "circle":
        return now.model_copy(update={"width": width})
    return Outline(shape="rect", width=width, height=height, corner=now.corner, margin=now.margin)


def read_points(path: Path) -> list[tuple[float, float]]:
    """Corners in mm: a JSON list of pairs, or one "x y" or "x,y" per line."""
    with path.open(encoding="utf-8") as f:
        text = f.read(MAX_POINTS_FILE + 1)
    if len(text) > MAX_POINTS_FILE:
        raise ValueError(f"{path} is too large for a list of corners")
    try:
        rows = json.loads(text) if text.lstrip().startswith("[") else [
            re.split(r"[\s,;]+", line.strip()) for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]  # fmt: skip
        points = [(float(x), float(y)) for x, y in rows]
    except (TypeError, ValueError):
        raise ValueError(f"{path} is not a list of corners, one x and y each") from None
    if not all(math.isfinite(v) for p in points for v in p):
        raise ValueError(f"{path} has a corner that is not a number")
    if len(points) > 3 and points[0] == points[-1]:
        points.pop()
    return points


def parse_outline(text: str) -> dict[str, Any]:
    """`fit`, `40x30`, `circle:40` or a file with corners, as fields of an outline."""
    if text == "fit":
        return {"shape": "fit"}
    number = r"(\d+(?:\.\d+)?)"
    if found := re.fullmatch(rf"{number}x{number}", text, re.IGNORECASE):
        return {"shape": "rect", "width": float(found[1]), "height": float(found[2])}
    if found := re.fullmatch(rf"circle:{number}", text):
        return {"shape": "circle", "width": float(found[1])}
    if not Path(text).expanduser().is_file():
        raise ValueError(f"{text!r} is not fit, 40x30, circle:40 or a file with corners")
    return {"shape": "polygon", "points": read_points(Path(text).expanduser())}
