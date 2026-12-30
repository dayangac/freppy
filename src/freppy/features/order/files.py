from __future__ import annotations

import csv
import io
import re
import shutil
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

from ...author.copper import WIRE_LINK
from ...ingest import run_kicad_cli
from ...ingest.kicad_board import load_board
from ...ingest.sexpr import atoms, child, children, parse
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
_ROW = re.compile(r'(".*"),(-?[\d.]+),(-?[\d.]+),(-?[\d.]+),(top|bottom)', re.DOTALL)
_NEAR = 2e-3
_DATE = (2026, 1, 1, 0, 0, 0)


@dataclass
class Files:
    """`gerbers` by layer, `drills` by kind, each a path."""

    gerbers: dict[str, Path]
    drills: dict[str, Path]
    parts: Path
    placement: Path
    rows: list[Row]
    # Why a part is in neither list.
    left_out: dict[str, str] = field(default_factory=dict)
    # Parts that KiCad's own placement file has elsewhere, and those that share a reference.
    unlike: list[str] = field(default_factory=list)
    twice: dict[str, Row] = field(default_factory=dict)
    # Parts whose value in the lists is not the one that the board shows.
    values: dict[str, tuple[str, str]] = field(default_factory=dict)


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


def _shown(number: str) -> str:
    return "" if number in ("~", "-", "?") else number


def placed(board: Path) -> list[tuple[Part, str, set[str]]]:
    """Each part of a board file with its own reference and KiCad's options for it."""
    root = parse(board.read_text(encoding="utf-8", errors="replace"))
    found = []
    nodes = children(root, "footprint", "module")
    for node, part in zip(nodes, load_board(board)[1], strict=True):
        fields = [atoms(n) for n in children(node, "property", "fp_text")]
        ref = next((f[1] for f in fields if len(f) > 1 and f[0].lower() == "reference"), "")
        found.append((part, ref, set(atoms(child(node, "attr")))))
    return found


def _natural(ref: str) -> list:
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", ref)]


def _positions(board: Path, folder: Path) -> list[tuple[str, float, float, float, str]]:
    """KiCad's own placement file: the text of each row, place, angle and side.

    KiCad does not escape quotes, so only the numbers at the end of a row can be trusted.
    """
    made = run_kicad_cli(
        ["pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp"],
        board,
        folder / "pos.csv",
    )
    text = made.read_text(encoding="utf-8")
    made.unlink()
    found, head = [], ""
    for line in text.splitlines()[1:]:
        head += line
        if row := _ROW.fullmatch(head):
            found.append((row[1], float(row[2]), float(row[3]), float(row[4]), row[5]))
            head = ""
    return found


def _unlike(rows: list[Row], raw: dict[str, str], kicad: list[tuple]) -> list[str]:
    """Parts that KiCad's own placement file does not have at the same place."""

    def same(row: Row, other: tuple) -> bool:
        head, x, y, rotation, side = other
        turn = (row.rotation - rotation + 180) % 360 - 180
        return (
            head.startswith(f'"{raw[row.ref]}",')
            and abs(row.x - x) < _NEAR and abs(row.y - y) < _NEAR
            and (abs(turn) < _NEAR or abs(turn + 360) < _NEAR) and row.side == side
        )  # fmt: skip

    return [row.ref for row in rows if not any(same(row, other) for other in kicad)]


def write_files(
    board: Path, design: Design, layers: int, maker: Maker, name: str, folder: Path,
    turns: dict[str, float] | None = None, off_bom: frozenset[str] = frozenset(),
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
    rows, left_out, raw, shown = _rows(board, design, maker, off_bom)
    unlike = _unlike(rows, raw, _positions(board, folder))
    rows = [replace(r, rotation=r.rotation + (turns or {}).get(r.ref, 0)) for r in rows]
    groups: dict[tuple, list[Row]] = defaultdict(list)
    for row in rows:
        groups[row.value, row.package, row.number, row.mpn, row.smd].append(row)
    parts, placement = folder / f"{name}-parts.csv", folder / f"{name}-placement.csv"
    listed = [maker.bom_row(i, g) for i, g in enumerate(groups.values(), 1)]
    parts.write_text(table(maker.bom, listed), encoding="utf-8-sig", newline="")
    placed = [maker.cpl_row(r) for r in rows]
    placement.write_text(table(maker.cpl, placed), encoding="utf-8", newline="")
    seen = Counter(raw[r.ref] for r in rows)
    twice = {r.ref: replace(r, ref=raw[r.ref]) for r in rows if seen[raw[r.ref]] > 1}
    values = {r.ref: (r.value, shown[r.ref]) for r in rows if _differ(r.value, shown[r.ref])}
    return Files(gerbers, drills, parts, placement, rows, left_out, unlike, twice, values)


def _differ(listed: str, shown: str) -> bool:
    known = shown.strip() not in ("", "~") and "${" not in listed + shown
    return known and listed.strip() != shown.strip()


def _rows(
    board: Path, design: Design, maker: Maker, off_bom: frozenset[str]
) -> tuple[list[Row], dict[str, str], dict[str, str], dict[str, str]]:
    """Parts to place, why others are left out, and the reference and value in the file."""
    by_ref = {p.ref: p for p in design.parts}
    drilled = {p.ref for p in design.board.pads if p.drill and p.plated}
    rows, left_out, raw, shown = [], {}, {}, {}
    for on_board, name, flags in placed(board):
        ref = on_board.ref
        part = by_ref.get(ref) or on_board
        if part.value == WIRE_LINK:
            continue  # Bare wire that the user solders, not a part to buy.
        if part.dnp or on_board.dnp:
            left_out[ref] = "marked as not fitted"
        elif "exclude_from_bom" in flags or ref in off_bom:
            left_out[ref] = "excluded from the bill of materials"
        elif "exclude_from_pos_files" in flags:
            left_out[ref] = "excluded from the placement file"
        else:
            raw[ref], shown[ref], at = name, on_board.value or "", on_board.placement
            rows.append(
                Row(ref, part.value or on_board.value,
                    (on_board.footprint or "").rpartition(":")[2], number_of(part, maker),
                    ref not in drilled, at.x, -at.y, at.rotation, at.side,
                    _shown(part.mpn or on_board.mpn or ""))
            )  # fmt: skip
    ordered = {ref: left_out[ref] for ref in sorted(left_out, key=_natural)}
    return sorted(rows, key=lambda r: _natural(r.ref)), ordered, raw, shown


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
