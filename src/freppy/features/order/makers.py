from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

READ = "2026-12-29"
MPN = "Manufacturer Part #"


@dataclass(frozen=True)
class Row:
    """One part as it goes into the files. `number` is the maker's or manufacturer's part number."""

    ref: str
    value: str
    package: str
    number: str
    smd: bool
    x: float = 0
    y: float = 0
    rotation: float = 0
    side: str = "top"
    # The manufacturer's part number, also when `number` is a shop's.
    mpn: str = ""


@dataclass(frozen=True)
class Page:
    url: str
    says: str
    read: str = READ


@dataclass(frozen=True)
class Maker:
    """File formats of one maker. `numbers`: part fields that hold its own part number."""

    name: str
    title: str
    machine: str
    number_name: str
    numbers: tuple[str, ...]
    bom: tuple[str, ...]
    bom_row: Callable[[int, list[Row]], list[str]]
    cpl: tuple[str, ...]
    cpl_row: Callable[[Row], list[str]]
    # Which column holds what, to read the finished files back.
    bom_reads: dict[str, str]
    cpl_reads: dict[str, str]
    gerber: tuple[str, ...] = ()
    pages: tuple[Page, ...] = ()
    notes: tuple[str, ...] = ()


def _mm(value: float) -> str:
    return f"{value:.4f}"


def _angle(value: float) -> str:
    return f"{value % 360:.4f}".rstrip("0").rstrip(".")


def _refs(rows: list[Row]) -> str:
    return ",".join(r.ref for r in rows)


def _kind(row: Row) -> str:
    return "SMD" if row.smd else "Thru-hole"


JLCPCB = Maker(
    name="jlcpcb",
    title="JLCPCB",
    machine="jlcpcb",
    number_name="LCSC part number",
    numbers=("lcsc", "lcscpart", "lcscpartnumber", "lcscpn", "jlcpcbpart", "jlcpcbpartnumber",
             "jlcpart", "jlc"),
    bom=("Comment", "Designator", "Footprint", "JLCPCB Part #", MPN),
    bom_row=lambda i, rows: [rows[0].value, _refs(rows), rows[0].package, rows[0].number,
                             rows[0].mpn],
    bom_reads={"refs": "Designator", "package": "Footprint", "number": "JLCPCB Part #",
               "value": "Comment", "mpn": MPN},
    cpl_reads={"ref": "Designator", "x": "Mid X", "y": "Mid Y", "side": "Layer",
               "rotation": "Rotation"},
    cpl=("Designator", "Mid X", "Mid Y", "Layer", "Rotation"),
    cpl_row=lambda r: [r.ref, f"{_mm(r.x)}mm", f"{_mm(r.y)}mm", r.side.capitalize(),
                       _angle(r.rotation)],
    pages=(
        Page("https://jlcpcb.com/help/article/how-to-generate-gerber-and-drill-files-in-kicad-9",
             "layers, Protel file names, X2, 4.6 mm, drill in mm with decimals, PTH and NPTH in "
             "two files, one zip; page of 2026-11-10"),
        Page("https://jlcpcb.com/help/article/bill-of-materials-for-pcb-assembly",
             "columns of the parts list, with the sample file; page of 2026-09-09"),
        Page("https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly",
             "columns of the placement file, mm, turn counter-clockwise; page of 2026-09-09"),
    ),
)  # fmt: skip

PCBWAY = Maker(
    name="pcbway",
    title="PCBWay",
    machine="pcbway",
    number_name="manufacturer's part number",
    numbers=(),
    bom=("Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value",
         "Package/Footprint", "Type", "Your Instructions / Notes"),
    bom_row=lambda i, rows: [str(i), _refs(rows), str(len(rows)), "", rows[0].number,
                             rows[0].value, rows[0].package, _kind(rows[0]), ""],
    bom_reads={"refs": "Designator", "package": "Package/Footprint", "number": "Mfg Part #",
               "value": "Description / Value", "count": "Qty"},
    cpl_reads={"ref": "Designator", "x": "Mid X", "y": "Mid Y", "side": "TB",
               "rotation": "Rotation"},
    cpl=("Designator", "Footprint", "Mid X", "Mid Y", "TB", "Rotation", "Comment"),
    cpl_row=lambda r: [r.ref, r.package, f"{_mm(r.x)}mm", f"{_mm(r.y)}mm",
                       "T" if r.side == "top" else "B", _angle(r.rotation), r.value],
    gerber=("--no-x2",),
    pages=(
        Page("https://www.pcbway.com/blog/help_center/Generate_Gerber_file_from_Kicad.html",
             "Protel file names, no extended X2 format; page of 2017-07-03"),
        Page("https://www.pcbway.com/assembly-file-requirements.html",
             "contents of the parts list and the placement file, with sample files; no date"),
        Page("https://www.pcbway.com/helpcenter/generate_gerber/"
             "How_to_Export_Gerber__BOM__and_Pick_and_Place_Files_in_KiCad_9_0.html",
             "the steps in KiCad 9, its options only as pictures; page of 2025-09-11 or "
             "2025-11-09"),
    ),
    notes=("PCBWay's text gives no rule for drill files with plated and unplated holes apart.",),
)  # fmt: skip

PLAIN = Maker(
    name="plain",
    title="Any maker",
    machine="",
    number_name="part number",
    numbers=("lcsc", "lcscpart", "digikey", "mouser"),
    bom=("Reference", "Quantity", "Value", "Footprint", "Part number", MPN),
    bom_row=lambda i, rows: [_refs(rows), str(len(rows)), rows[0].value, rows[0].package,
                             rows[0].number, rows[0].mpn],
    bom_reads={"refs": "Reference", "package": "Footprint", "number": "Part number",
               "value": "Value", "count": "Quantity", "mpn": MPN},
    cpl_reads={"ref": "Reference", "x": "X mm", "y": "Y mm", "side": "Side",
               "rotation": "Rotation"},
    cpl=("Reference", "Value", "Footprint", "X mm", "Y mm", "Rotation", "Side"),
    cpl_row=lambda r: [r.ref, r.value, r.package, _mm(r.x), _mm(r.y), _angle(r.rotation), r.side],
    notes=("The column names are freppy's own, not a maker's.",),
)  # fmt: skip

MAKERS = {m.name: m for m in (JLCPCB, PCBWAY, PLAIN)}


def get_maker(name: str) -> Maker:
    if name not in MAKERS:
        raise ValueError(f"unknown maker {name[:40]!r}; known: {', '.join(MAKERS)}")
    return MAKERS[name]
