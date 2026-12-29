from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

MAX_SVG = 60_000_000
# Colours of KiCad's own theme; the page paints each role with a colour of its own.
ROLES = {
    "#840000": "body",
    "#A90000": "pin",
    "#006464": "field",
    "#009600": "wire",
    "#0F0F0F": "label",
    "#725600": "sheet",
    "#000084": "mark",
    "#0000C2": "note",
    "#FFFFC2": "paper",
}
_STYLE = re.compile(r"([a-z-]+)\s*:\s*([^;]+)")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_PATH = re.compile(r"[MLAZmz]|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_NEEDS = {"M": 2, "L": 2, "A": 7, "Z": 0}


@dataclass
class Shape:
    """Strokes and areas of one look. `d` is an SVG path in millimetres."""

    line: str | None
    fill: str | None
    width: float
    dash: tuple[float, ...]
    d: str


@dataclass
class Picture:
    width: float
    height: float
    shapes: list[Shape] = field(default_factory=list)
    left_out: int = 0
    # Around everything that is drawn: x0, y0, x1, y1.
    bounds: tuple[float, float, float, float] | None = None


def _short(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _path(text: str) -> list[tuple[str, list[float]]]:
    """Only absolute moves, lines, arcs and closings, which is all that KiCad writes."""
    found: list[tuple[str, list[float]]] = []
    for token in _PATH.findall(text):
        if token[0].isalpha():
            found.append((token.upper(), []))
            continue
        if not found:
            return []
        letter, numbers = found[-1]
        if len(numbers) == _NEEDS[letter]:
            if not numbers:
                return []
            found.append(("L" if letter == "M" else letter, numbers := []))
        numbers.append(float(token))
    return found if all(len(v) == _NEEDS[k] for k, v in found) else []


def _attr(item: ET.Element, *names: str) -> list[float]:
    return [float(m[0]) if (m := _NUMBER.match(item.get(n, "0"))) else 0.0 for n in names]


def _shape(item: ET.Element, tag: str) -> list[tuple[str, list[float]]]:
    if tag == "path":
        return _path(item.get("d", ""))
    if tag == "rect":
        x, y, w, h = _attr(item, "x", "y", "width", "height")
        return [
            ("M", [x, y]),
            ("L", [x + w, y]),
            ("L", [x + w, y + h]),
            ("L", [x, y + h]),
            ("Z", []),
        ]
    if tag == "circle":
        x, y, r = _attr(item, "cx", "cy", "r")
        half = [r, r, 0, 1, 0]
        return [("M", [x - r, y]), ("A", [*half, x + r, y]), ("A", [*half, x - r, y]), ("Z", [])]
    pairs = [float(v) for v in _NUMBER.findall(item.get("points", ""))]
    steps = [("L", list(p)) for p in zip(pairs[::2], pairs[1::2], strict=False)]
    if steps:
        steps[0] = ("M", steps[0][1])
        if tag == "polygon":
            steps.append(("Z", []))
    return steps


def _role(color: str | None, area: bool) -> str | None:
    if color is None or color == "none":
        return None
    return ROLES.get(color.upper(), "paper" if area else "other")


def read_picture(text: str) -> Picture:
    """KiCad's SVG of a sheet as plain strokes. Nothing else of the file is passed on."""
    if len(text) > MAX_SVG or "<!ENTITY" in text:
        raise ValueError("the drawing of this sheet is too large")
    root = ET.fromstring(text)
    box = [float(v) for v in _NUMBER.findall(root.get("viewBox", ""))]
    if len(box) != 4:
        raise ValueError("the drawing of this sheet has no size")
    made = Picture(round(box[2], 2), round(box[3], 2))
    last: tuple | None = None
    parts: list[str] = []
    pen: tuple[str, str] | None = None
    xs: list[float] = []
    ys: list[float] = []

    def close() -> None:
        if last and parts:
            made.shapes.append(Shape(*last, "".join(parts)))
        parts.clear()

    def visit(item: ET.Element, style: dict[str, str]) -> None:
        nonlocal last, pen
        tag = item.tag.rsplit("}", 1)[-1]
        if tag in ("text", "title", "desc", "defs"):
            return
        if tag == "image":
            made.left_out += 1
            return
        style = {**style, **dict(_STYLE.findall(item.get("style", "")))}
        if tag in ("path", "rect", "circle", "polyline", "polygon") and (
            steps := _shape(item, tag)
        ):
            width = float(m[0]) if (m := _NUMBER.match(style.get("stroke-width", "0"))) else 0.0
            dash = tuple(float(v) for v in _NUMBER.findall(style.get("stroke-dasharray", "")))
            fill = _role(style.get("fill"), True)
            look = (_role(style.get("stroke"), False), fill, round(width, 3), dash)
            if look != last:
                close()
                last, pen = look, None
            for letter, numbers in steps:
                shown = [_short(v) for v in numbers]
                spot = (shown[-2], shown[-1]) if shown else None
                # KiCad writes each stroke of a letter alone; joined they are a third of the size.
                if letter == "M" and spot == pen and fill is None:
                    continue
                parts.append(letter + " ".join(shown))
                pen = spot
                if numbers:
                    xs.append(numbers[-2])
                    ys.append(numbers[-1])
        for child in item:
            visit(child, style)

    visit(root, {})
    close()
    if xs:
        made.bounds = tuple(round(v, 2) for v in (min(xs), min(ys), max(xs), max(ys)))
    return made


__all__ = ["ROLES", "Picture", "Shape", "read_picture"]
