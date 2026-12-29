from __future__ import annotations

import re
from dataclasses import dataclass

from . import packages

JOIN = 0.6
FAR = 3.0
UNCLEAR = "\ufffd"
_STEPS = [(0, -1), (1, 0), (0, 1), (-1, 0)]


@dataclass
class Label:
    """A run of characters on one line, upright or turned by 90 degrees."""

    text: str
    upright: bool
    x0: float
    y0: float
    x1: float
    y1: float
    size: float

    @property
    def middle(self) -> tuple[float, float]:
        return (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2


@dataclass
class Layout:
    """The numbers of one four-sided drawing, in pin order."""

    sides: list[list[Label]]

    @property
    def box(self) -> tuple[float, float, float, float]:
        spots = [n.middle for side in self.sides for n in side]
        xs, ys = [x for x, _ in spots], [y for _, y in spots]
        return min(xs), min(ys), max(xs), max(ys)


@dataclass
class _Piece:
    text: str
    upright: bool
    sign: int
    base: float
    start: float
    end: float
    size: float


def _pieces(glyphs: list[list]) -> list[_Piece]:
    """Characters drawn one after another, each beside the last."""
    out: list[_Piece] = []
    for text, x0, y0, x1, y1, size in glyphs:
        dx, dy = x1 - x0, y1 - y0
        if size <= 0 or min(abs(dx), abs(dy)) > 0.1 * size:
            continue
        upright = abs(dx) >= abs(dy)
        sign = 1 if (dx if upright else dy) >= 0 else -1
        base = y0 if upright else x0
        start, end = (sign * x0, sign * x1) if upright else (sign * y0, sign * y1)
        last = out[-1] if out else None
        if (
            last
            and (last.upright, last.sign) == (upright, sign)
            and abs(last.base - base) < 0.12 * size
            and -0.2 * size < start - last.end <= JOIN * size
        ):
            last.text += (" " if start - last.end > 0.15 * size else "") + text
            last.end = max(last.end, end)
        else:
            out.append(_Piece(text, upright, sign, base, start, end, size))
    return out


def labels(glyphs: list[list]) -> list[Label]:
    """Pieces joined into labels by position alone; their order in the file means nothing."""
    rows: list[list[_Piece]] = []
    for piece in sorted(_pieces(glyphs), key=lambda p: (p.upright, p.sign, p.base)):
        last = rows[-1][-1] if rows else None
        same = last and (last.upright, last.sign) == (piece.upright, piece.sign)
        if same and piece.base - last.base <= 0.12 * piece.size:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    joined: list[_Piece] = []
    for row in rows:
        row.sort(key=lambda p: p.start)
        for i, piece in enumerate(row):
            gap = piece.start - joined[-1].end if i else 0.0
            if i and gap <= JOIN * piece.size:
                between = (
                    UNCLEAR if gap < -1.2 * piece.size else " " if gap > 0.15 * piece.size else ""
                )
                joined[-1].text += between + piece.text
                joined[-1].end = max(joined[-1].end, piece.end)
            else:
                joined.append(piece)
    return [_label(p) for p in joined]


def _label(p: _Piece) -> Label:
    low, high = sorted((p.sign * p.start, p.sign * p.end))
    # The middle of the letters, not their baseline, lines up with a pin.
    middle = p.base + 0.35 * p.size * (p.sign if p.upright else -p.sign)
    if p.upright:
        return Label(p.text, True, low, middle, high, middle, p.size)
    return Label(p.text, False, middle, low, middle, high, p.size)


def _chains(spots: dict[int, list[Label]], first: int, count: int, step: tuple) -> list:
    """Every evenly spaced straight run of `count` consecutive numbers in one direction."""
    dx, dy = step
    found = []
    for a in spots.get(first, []):
        for b in spots.get(first + 1, []):
            (ax, ay), (bx, by) = a.middle, b.middle
            pitch = (bx - ax) * dx + (by - ay) * dy
            if pitch < 0.8 * a.size or abs((bx - ax) * dy + (by - ay) * dx) > 0.5 * a.size:
                continue
            run = [a, b]
            for k in range(2, count):
                (px, py), start = run[-1].middle, run[0].middle
                near = []
                for n in spots.get(first + k, []):
                    x, y = n.middle
                    ahead = (x - px) * dx + (y - py) * dy
                    aside = abs((x - start[0]) * dy + (y - start[1]) * dx)
                    # Left-aligned numbers shift the middle between 9 and 10.
                    if abs(ahead - pitch) < 0.3 * pitch and aside < 0.5 * n.size:
                        near.append(n)
                if len(near) != 1:
                    break
                run.append(near[0])
            if len(run) == count:
                found.append(run)
    return found


def _is_ring(sides: list[list[Label]]) -> bool:
    left, bottom, right, top = ([n.middle for n in side] for side in sides)
    xs, ys = [x for x, _ in bottom + top], [y for _, y in left + right]
    return (
        max(x for x, _ in left) < min(xs)
        and max(xs) < min(x for x, _ in right)
        and max(y for _, y in bottom) < min(ys)
        and max(ys) < min(y for _, y in top)
        and abs(left[0][1] - right[-1][1]) < abs(left[0][1] - left[1][1])
        and abs(bottom[0][0] - top[-1][0]) < abs(bottom[0][0] - bottom[1][0])
    )


def layouts(found: list[Label], pins: int) -> list[Layout]:
    """Four-sided drawings numbered 1 to `pins` counter-clockwise from the top left."""
    spots: dict[int, list[Label]] = {}
    for label in found:
        if re.fullmatch(r"[1-9]\d{0,2}", label.text) and int(label.text) <= pins:
            spots.setdefault(int(label.text), []).append(label)
    if pins % 2 or pins < 16 or len(spots) != pins:
        return []
    out = []
    for tall in range(3, pins // 2 - 2):
        wide = pins // 2 - tall
        starts = [1, 1 + tall, 1 + tall + wide, 1 + 2 * tall + wide]
        runs = [
            _chains(spots, start, size, step)
            for start, size, step in zip(starts, (tall, wide, tall, wide), _STEPS, strict=True)
        ]
        out += [
            Layout([a, b, c, d])
            for a in runs[0]
            for b in runs[1]
            for c in runs[2]
            for d in runs[3]
            if _is_ring([a, b, c, d])
        ]
    return out


def _beside(number: Label, side: int, outward: bool, pitch: float, texts: list[Label]) -> list:
    """Labels on the pin's own line, nearest first."""
    upright = side in (0, 2)
    away = (-1 if side in (0, 1) else 1) * (1 if outward else -1)
    at, level = number.middle if upright else number.middle[::-1]
    half = (number.x1 - number.x0 if upright else number.y1 - number.y0) / 2
    out = []
    for t in texts:
        if t.upright != upright:
            continue
        low, high, base = (t.x0, t.x1, t.y0) if upright else (t.y0, t.y1, t.x0)
        gap = (low - at if away > 0 else at - high) - half
        if abs(base - level) < 0.35 * pitch and gap > -0.5 * number.size:
            out.append((gap, gap + high - low, t))
    line, reach = [], 0.0
    for gap, end, t in sorted(out, key=lambda x: x[0]):
        if gap - reach > FAR * pitch:
            break
        line.append(t)
        reach = max(reach, end)
    return line


def read_names(layout: Layout, found: list[Label]) -> dict[int, str]:
    """The one label beside each number. A pin with none or several is left out."""
    texts = [t for t in found if re.search(r"[A-Za-z]", t.text)]
    picked: dict[int, Label] = {}
    number = 0
    for side, run in enumerate(layout.sides):
        (ax, ay), (bx, by) = run[0].middle, run[1].middle
        pitch = abs(bx - ax) + abs(by - ay)
        outer, inner = (
            [_beside(n, side, outward, pitch, texts) for n in run] for outward in (True, False)
        )
        # Names stand on one side of the numbers. Text on both could be nets or notes.
        both = sum(map(bool, outer)), sum(map(bool, inner))
        lines = outer if both[0] > both[1] else inner
        clear = min(both) <= len(run) // 4
        for line in lines:
            number += 1
            if clear and len(line) == 1:
                picked[number] = line[0]
    used = [id(t) for t in picked.values()]
    return {n: t.text for n, t in picked.items() if used.count(id(t)) == 1}


def split_name(text: str) -> tuple[str, str] | None:
    """The pin's name and the functions in brackets, or None if the label is not one clear name."""
    if text.count("(") != text.count(")") or text.count("(") > 1:
        return None
    inside = re.search(r"\(([^()]*)\)", text)
    name = re.sub(r"\([^()]*\)", " ", text).strip()
    if not re.fullmatch(rf"[^\s(){UNCLEAR}]{{1,24}}", name) or not re.search(r"[A-Za-z]", name):
        return None
    return name, inside[1].replace(" ", "") if inside else ""


def _captions(layout: Layout, others: list[Layout], found: list[Label]) -> set[str]:
    """Package names printed in or around this drawing, and nearer to it than to another."""

    def distance(label: Label, box: tuple) -> float:
        x, y = label.middle
        return max(box[0] - x, x - box[2], 0) + max(box[1] - y, y - box[3], 0)

    out: set[str] = set()
    x0, y0, x1, y1 = layout.box
    for label in found:
        kinds = packages.families(label.text)
        mine = distance(label, layout.box) if kinds else 0
        near = kinds and mine <= max(x1 - x0, y1 - y0)
        if near and all(mine < distance(label, o.box) for o in others):
            out |= kinds
    return out


def read_page(glyphs: list[list], pins: int, fitted: set[str]) -> list[dict[int, str]]:
    """The pin labels of each drawing for this package. Raises ValueError if the page holds a
    drawing that cannot be read, since that one could be the right one."""
    found = labels(glyphs)
    rings = layouts(found, pins)
    if not rings:
        return []
    texts = [n.text for n in found]
    upper = range(pins // 2, pins + 1)
    if 2 * sum(texts.count(str(k)) > len(rings) for k in upper) >= len(upper):
        raise ValueError("the page holds a drawing that could not be read")
    out = []
    for ring in rings:
        others = [o for o in rings if o is not ring]
        if _captions(ring, others, found) & fitted:
            out.append(read_names(ring, found))
    return out


def read(pages: dict[int, list[list]], pins: int, fitted: set[str]) -> tuple[int, dict[int, str]]:
    """The page and pin labels of the drawing for this package. Raises ValueError if there is
    none, or if two of them differ."""
    drawn = [(n, names) for n, g in sorted(pages.items()) for names in read_page(g, pins, fitted)]
    if not drawn:
        raise ValueError("no readable drawing of this package")
    page, best = max(drawn, key=lambda d: len(d[1]))
    for _, names in drawn:
        if any(best.get(k, v) != v for k, v in names.items()):
            raise ValueError("the datasheet has drawings with different pinouts for this package")
    return page, best
