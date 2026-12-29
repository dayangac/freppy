from __future__ import annotations

import csv
import io
import re
import shutil
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ...author.copper import WIRE_LINK
from ...ingest import run_kicad_cli
from ...models import Design, Part
from .makers import Maker, Row

# KiCad's names for the Protel file extensions, by layer.
EXTENSION = {
    "F.Cu": "gtl", "B.Cu": "gbl", "F.Mask": "gts", "B.Mask": "gbs", "F.Silkscreen": "gto",
    "B.Silkscreen": "gbo", "F.Paste": "gtp", "B.Paste": "gbp", "Edge.Cuts": "gm1",
    "In1.Cu": "g1", "In2.Cu": "g2",
}  # fmt: skip
_CLI = {"F.Silkscreen": "F.SilkS", "B.Silkscreen": "B.SilkS"}
SMALL = 20_000_000
_DATE = (2026, 1, 1, 0, 0, 0)


@dataclass
class Files:
    """`gerbers` by layer, `drills` by kind, each a path."""

    gerbers: dict[str, Path]
    drills: dict[str, Path]
    parts: Path
    placement: Path
    rows: list[Row]
    left_out: list[str] = field(default_factory=list)


def safe_name(name: str) -> str:
    """English letters only, because JLCPCB asks for English file names."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40] or "board"


def copper_of(design: Design, layers: int) -> list[str]:
    if layers == 1:
        tracks = [t.layer for t in design.board.tracks]
        smd = [n for p in design.board.pads if not p.drill for n in p.layers if n.endswith(".Cu")]
        both = tracks or smd
        return ["B.Cu"] if both.count("B.Cu") > both.count("F.Cu") else ["F.Cu"]
    return ["F.Cu", *(["In1.Cu", "In2.Cu"] if layers == 4 else []), "B.Cu"]


def layers_of(design: Design, layers: int) -> list[str]:
    return [*copper_of(design, layers), "F.Mask", "B.Mask", "F.Silkscreen", "B.Silkscreen",
            "F.Paste", "B.Paste", "Edge.Cuts"]  # fmt: skip


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def number_of(part: Part, maker: Maker) -> str:
    """The part number that this maker looks parts up by; empty if the design has none."""
    fields = {_key(k): v.strip() for k, v in part.fields.items()}
    for name in maker.numbers:
        if (value := fields.get(name, "")) and value not in ("~", "-", "?"):
            return value
    return "" if maker.name == "jlcpcb" else part.mpn or ""


def cell(text: str) -> str:
    """A design is untrusted: a spreadsheet must not run a value as a formula."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return "'" + text if re.match(r"[=@+\-]", text) and not _plain_number(text) else text


def _plain_number(text: str) -> bool:
    return bool(re.fullmatch(r"[+-]?\d+(\.\d+)?(mm)?", text))


def table(head: tuple[str, ...], rows: list[list[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(head)
    writer.writerows([[cell(c) for c in row] for row in rows])
    return out.getvalue()


def _natural(ref: str) -> list:
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", ref)]


def _positions(board: Path, folder: Path) -> list[dict[str, str]]:
    made = run_kicad_cli(
        ["pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp"],
        board,
        folder / "pos.csv",
    )
    text = made.read_text(encoding="utf-8")
    made.unlink()
    return list(csv.DictReader(io.StringIO(text)))


def write_files(
    board: Path, design: Design, layers: int, maker: Maker, name: str, folder: Path,
    turns: dict[str, float] | None = None,
) -> Files:  # fmt: skip
    """Everything a maker asks for, made by KiCad from the filled `board`."""
    folder.mkdir(parents=True, exist_ok=True)
    wanted = layers_of(design, layers)
    raw = folder / "raw"
    run_kicad_cli(
        ["pcb", "export", "gerbers", "--layers", ",".join(_CLI.get(n, n) for n in wanted),
         "--precision", "6", *maker.gerber],
        board, raw,
    )  # fmt: skip
    gerbers = {}
    for layer in wanted:
        found = [p for p in raw.iterdir() if p.suffix.lower() == f".{EXTENSION[layer]}"]
        if not found and not layer.endswith((".Cu", ".Cuts")):
            continue  # The board has this layer switched off.
        if len(found) != 1:
            raise ValueError(f"KiCad wrote {len(found)} files for {layer}")
        gerbers[layer] = found[0].rename(folder / f"{name}-{layer.replace('.', '_')}{found[0].suffix}")  # fmt: skip
    holes = folder / "holes"
    run_kicad_cli(
        ["pcb", "export", "drill", "--format", "excellon", "--drill-origin", "absolute",
         "--excellon-zeros-format", "decimal", "--excellon-units", "mm",
         "--excellon-oval-format", "alternate", "--excellon-separate-th"],
        board, holes,
    )  # fmt: skip
    drills = {}
    for path in holes.iterdir():
        kind = path.stem.rsplit("-", 1)[-1]
        if path.suffix != ".drl" or kind not in ("PTH", "NPTH"):
            raise ValueError(f"KiCad wrote an unknown drill file {path.name!r}")
        drills[kind] = path.rename(folder / f"{name}-{kind}.drl")
    for left in (raw, holes):
        shutil.rmtree(left)
    rows, left_out = _rows(board, design, maker, folder, turns or {})
    groups: dict[tuple, list[Row]] = defaultdict(list)
    for row in rows:
        groups[row.value, row.package, row.number, row.smd].append(row)
    parts, placement = folder / f"{name}-parts.csv", folder / f"{name}-placement.csv"
    listed = [maker.bom_row(i, g) for i, g in enumerate(groups.values(), 1)]
    parts.write_text(table(maker.bom, listed), encoding="utf-8-sig", newline="")
    placed = [maker.cpl_row(r) for r in rows]
    placement.write_text(table(maker.cpl, placed), encoding="utf-8", newline="")
    return Files(gerbers, drills, parts, placement, rows, left_out)


def _rows(
    board: Path, design: Design, maker: Maker, folder: Path, turns: dict[str, float]
) -> tuple[list[Row], list[str]]:
    by_ref = {p.ref: p for p in design.parts}
    drilled = {p.ref for p in design.board.pads if p.drill and p.plated}
    rows, left_out = [], []
    listed = set()
    for item in _positions(board, folder):
        ref = item["Ref"]
        listed.add(ref)
        part = by_ref.get(ref) or Part(ref=ref, value=item["Val"])
        if part.value == WIRE_LINK:
            continue  # Bare wire that the user solders, not a part to buy.
        if part.dnp:
            left_out.append(ref)
            continue
        rows.append(
            Row(ref, part.value or item["Val"], item["Package"], number_of(part, maker),
                ref not in drilled, float(item["PosX"]), float(item["PosY"]),
                float(item["Rot"]) + turns.get(ref, 0),
                "bottom" if item["Side"] == "bottom" else "top")
        )  # fmt: skip
    left_out += [
        p.ref for p in design.parts if p.placement and p.ref not in listed and p.value != WIRE_LINK
    ]
    return sorted(rows, key=lambda r: _natural(r.ref)), sorted(set(left_out), key=_natural)


def _zip(files: list[tuple[str, bytes]]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files:
            info = zipfile.ZipInfo(name, _DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, content)
    return out.getvalue()


def pack(files: Files, name: str, about: str) -> bytes:
    """One zip: the inner zip is the upload for the board, the lists are the ones for assembly."""
    made = [*files.gerbers.values(), *files.drills.values()]
    inner = _zip([(p.name, p.read_bytes()) for p in made])
    lists = [(p.name, p.read_bytes()) for p in (files.parts, files.placement)]
    return _zip([(f"{name}-gerbers.zip", inner), *lists, ("read-me.txt", about.encode())])
