from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter
from collections.abc import Collection
from pathlib import Path

from ...author.copper import WIRE_LINK
from ...models import Design, Part
from .files import cell, number_of
from .makers import Maker
from .proof import TOLERANCE, LayerProof

ANGLE = 0.01


def _named(refs: list[str]) -> str:
    return ", ".join(refs[:6]) + (f" and {len(refs) - 6} more" if len(refs) > 6 else "")


def _read(path: Path, head: tuple[str, ...]) -> list[dict[str, str]]:
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    if not rows or tuple(rows[0]) != head:
        raise ValueError("the column names are not the maker's")
    if any(len(r) != len(head) for r in rows):
        raise ValueError("a row has too few or too many cells")
    return [dict(zip(head, r, strict=True)) for r in rows[1:]]


def _wanted(design: Design, left_out: Collection[str]) -> dict[str, Part]:
    return {p.ref: p for p in design.parts
            if p.placement and not p.dnp and p.value != WIRE_LINK and p.ref not in left_out}  # fmt: skip


def _item(path: Path, name: str, problems: list[tuple[str, list[str]]], reason: str) -> LayerProof:
    refs = sorted({r for _, found in problems for r in found})
    return LayerProof(
        layer=name, file=path.name, compared="list", ok=not problems, reason=reason,
        problem="; ".join(f"{text}: {_named(found)}" if found else text for text, found in problems),
        refs=refs,
    )  # fmt: skip


def _who(rows: list[str], wanted: dict[str, Part]) -> list[tuple[str, list[str]]]:
    seen = Counter(rows)
    found = [
        ("missing", [r for r in wanted if r not in seen]),
        ("not on the board", [r for r in seen if r not in wanted]),
        ("listed twice", [r for r, n in seen.items() if n > 1]),
    ]
    return [(text, refs) for text, refs in found if refs]


def check_parts(design: Design, path: Path, maker: Maker, left_out: Collection[str]) -> LayerProof:
    """The finished parts list against the parts of the board."""
    name, wanted, col = "Parts list", _wanted(design, left_out), maker.bom_reads
    try:
        rows = _read(path, maker.bom)
    except (OSError, ValueError, csv.Error) as exc:
        return _item(path, name, [(f"could not be read back: {exc}", [])], "")
    owner = [(ref, row) for row in rows for ref in row[col["refs"]].split(",") if ref]
    problems = _who([ref for ref, _ in owner], wanted)
    for key, text, value in (
        ("package", "another footprint", lambda p: (p.footprint or "").rpartition(":")[2]),
        ("number", "another part number", lambda p: number_of(p, maker)),
        ("value", "another value", lambda p: p.value),
        ("mpn", "another manufacturer's part number", lambda p: p.mpn or ""),
    ):
        if key not in col:
            continue
        wrong = [ref for ref, row in owner if ref in wanted and value(wanted[ref])
                 and row[col[key]] != cell(value(wanted[ref]))]  # fmt: skip
        if wrong:
            problems.append((text, wrong))
    if "count" in col:
        wrong = [row[col["refs"]] for row in rows
                 if row[col["count"]] != str(len(row[col["refs"]].split(",")))]  # fmt: skip
        if wrong:
            problems.append(("wrong quantity", wrong))
    return _item(path, name, problems, f"{len(wanted)} parts, each listed once")


def _mm(text: str) -> float:
    if not (m := re.fullmatch(r"(-?\d+(?:\.\d+)?)(?:mm)?", text)):
        raise ValueError(f"{text[:20]!r} is not a size in mm")
    return float(m[1])


def check_placement(
    design: Design,
    path: Path,
    maker: Maker,
    left_out: Collection[str],
    added: dict[str, float],
    unlike: Collection[str] = (),
) -> LayerProof:
    """The finished placement file against the footprint anchors of the board."""
    name, wanted, col = "Placement file", _wanted(design, left_out), maker.cpl_reads
    try:
        rows = _read(path, maker.cpl)
        read = [(r[col["ref"]], _mm(r[col["x"]]), -_mm(r[col["y"]]), float(r[col["rotation"]]),
                 {"t": "top", "b": "bottom"}.get(r[col["side"]][:1].lower())) for r in rows]  # fmt: skip
    except (OSError, ValueError, csv.Error) as exc:
        return _item(path, name, [(f"could not be read back: {exc}", [])], "")
    problems = _who([r[0] for r in read], wanted)
    moved, turned, flipped, worst = [], [], [], 0.0
    for ref, x, y, rotation, side in read:
        if ref not in wanted:
            continue
        at = wanted[ref].placement
        gap = math.dist((x, y), (at.x, at.y))
        worst = max(worst, gap)
        if gap > TOLERANCE:
            moved.append(ref)
        if side != at.side:
            flipped.append(ref)
        turn = (rotation - at.rotation - added.get(ref, 0) + 180) % 360 - 180
        if abs(turn) > ANGLE and abs(turn + 360) > ANGLE:
            turned.append(ref)
    for text, refs in (("at another place", moved), ("on the other side", flipped),
                       ("turned against the board", turned),
                       ("KiCad's own placement file differs", list(unlike))):  # fmt: skip
        if refs:
            problems.append((text, refs))
    item = _item(path, name, problems, f"place, side and angle of {len(wanted)} parts as in KiCad")
    item.difference = round(worst, 4)
    if moved:
        at = wanted[moved[0]].placement
        item.x, item.y = at.x, at.y
    return item
