"""Ten faults to plant in good order files, and in the board where they have a form there."""

from __future__ import annotations

import csv
import io
import re
import shutil
from dataclasses import replace
from pathlib import Path

from freppy.features.order.files import Files


def copy_of(files: Files, folder: Path) -> Files:
    shutil.copytree(files.parts.parent, folder)
    here = lambda p: folder / p.name
    return replace(
        files,
        gerbers={k: here(p) for k, p in files.gerbers.items()},
        drills={k: here(p) for k, p in files.drills.items()},
        parts=here(files.parts),
        placement=here(files.placement),
    )


def edit(path: Path, change) -> None:
    text = path.read_bytes().decode("utf-8")
    made = change(text)
    assert made != text, f"nothing planted in {path.name}"
    path.write_bytes(made.encode())


def cells(path: Path, ref: str, column: str, change) -> None:
    def new(text: str) -> str:
        mark = "\ufeff" if text.startswith("\ufeff") else ""
        rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
        for row in rows:
            if ref in row["Designator"].split(","):
                row[column] = change(row[column])
        out = io.StringIO()
        w = csv.DictWriter(out, rows[0].keys(), lineterminator="\r\n")
        w.writeheader()
        w.writerows(r for r in rows if r["Designator"])
        return mark + out.getvalue()

    edit(path, new)


def thinner(width: float):
    def new(text: str) -> str:
        return re.sub(rf"(%ADD\d+C,){width:.6f}\*%", rf"\g<1>{width / 2:.6f}*%", text)

    return new


def mirrored(text: str) -> str:
    # The board keeps its place on the page, so only the drawing is turned over.
    xs = [int(x) for x in re.findall(r"X(-?\d+)Y-?\d+(?:I-?\d+J-?\d+)?D0[123]\*", text)]
    total = min(xs) + max(xs)
    return re.sub(r"(?m)^X(-?\d+)(?=Y)", lambda m: f"X{total - int(m[1])}", text)


def swapped(ref: str):
    def new(text: str) -> str:
        text = re.sub(rf"TO\.P,{ref},1([*,])", rf"TO.P,{ref},#\1", text)
        text = re.sub(rf"TO\.P,{ref},2([*,])", rf"TO.P,{ref},1\1", text)
        return text.replace(f"TO.P,{ref},#", f"TO.P,{ref},2")

    return new


def open_edge(text: str) -> str:
    """Without the last line of the edge."""
    at = [m for m in re.finditer(r"X-?\d+Y-?\d+D02\*\nX-?\d+Y-?\d+D01\*\n", text)][-1]
    return text[: at.start()] + text[at.end() :]


def unpoured(text: str) -> str:
    return re.sub(r"G36\*.*?G37\*\n?", "", text, flags=re.DOTALL)


def plant_in_files(ref: str, supply_width: float, poured: str = "B.Cu") -> dict:
    """Name of the fault to what plants it."""
    half = lambda t: f"{(float(t) + 180) % 360:g}"
    other = {"Top": "Bottom", "Bottom": "Top"}.get

    def thin(f: Files) -> None:
        edit(f.gerbers["F.Cu"], thinner(supply_width))

    def pins(f: Files) -> None:
        for layer in ("F.Cu", "B.Cu"):
            if f"TO.P,{ref},1" in f.gerbers[layer].read_text(encoding="utf-8"):
                edit(f.gerbers[layer], swapped(ref))

    return {
        "turned connector": lambda f: cells(f.placement, ref, "Rotation", half),
        "thin supply track": thin,
        "missing hole": lambda f: edit(
            f.drills["PTH"], lambda t: re.sub(r"\nX[-\d.]+Y[-\d.]+(?=\n)", "", t, count=1)
        ),
        "swapped pin 1": pins,
        "missing layer": lambda f: f.gerbers["B.Cu"].unlink(),
        "mirrored layer": lambda f: edit(f.gerbers["B.Cu"], mirrored),
        "unfilled zone": lambda f: edit(f.gerbers[poured], unpoured),
        "part missing in the parts list": lambda f: cells(
            f.parts, ref, "Designator",
            lambda t: ",".join(r for r in t.split(",") if r != ref),
        ),
        "wrong side in the placement file": lambda f: cells(f.placement, ref, "Layer", other),
        "outline not closed": lambda f: edit(f.gerbers["Edge.Cuts"], open_edge),
    }  # fmt: skip
