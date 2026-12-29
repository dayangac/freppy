from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ...export.sexpr import node, nodes, parse
from ...ingest import run_kicad_cli
from ...ingest.kicad_files import sheet_tree
from ...models import Design
from .measure import Point, SheetReader, joins
from .picture import Picture, read_picture
from .shapes import Box

MAX_SHEETS = 100
MAX_FILE = 50_000_000


@dataclass
class Use:
    """One place where a sheet file is used. `path` is KiCad's path of ids to it."""

    title: str
    file: Path
    path: str
    svg: str


@dataclass
class Symbol:
    ref: str
    box: Box


@dataclass
class Marked:
    """Something on the sheet that belongs to a net."""

    net: str
    points: list[Point] = field(default_factory=list)
    box: Box | None = None


@dataclass
class Sheet:
    use: Use
    picture: Picture
    symbols: list[Symbol]
    pins: list[tuple[str, str, Point]]
    marks: list[Marked]


def uses(root: Path) -> list[Use]:
    """Every sheet of a design from the root down, each as often as it is used."""
    allowed = {p.resolve() for p in sheet_tree(root)}
    found: list[Use] = []

    def visit(file: Path, path: str, title: str, svg: str, above: tuple[Path, ...]) -> None:
        if len(found) >= MAX_SHEETS or file in above or file.stat().st_size > MAX_FILE:
            return
        tree = parse(file.read_text(encoding="utf-8", errors="replace"))
        own = node(tree, "uuid")
        path = path or f"/{own[1] if own else ''}"
        found.append(Use(title, file, path, svg))
        for item in nodes(tree, "sheet"):
            fields = {
                str(p[1]).replace(" ", "").lower(): str(p[2]) for p in nodes(item, "property")
            }
            name, there = fields.get("sheetname", ""), fields.get("sheetfile", "")
            child = (file.parent / there).resolve()
            ident = node(item, "uuid")
            if there and ident and child in allowed:
                visit(child, f"{path}/{ident[1]}", name, f"{svg}-{name}", (*above, file))

    visit(root.resolve(), "", "Main", root.stem, ())
    return found


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def pictures(root: Path) -> dict[str, Picture]:
    with tempfile.TemporaryDirectory(prefix="freppy-") as temp:
        folder = run_kicad_cli(
            ["sch", "export", "svg", "--exclude-drawing-sheet", "--no-background-color"],
            root, Path(temp) / "svg",
        )  # fmt: skip
        return {
            _plain(p.stem): read_picture(p.read_text(encoding="utf-8"))
            for p in sorted(folder.glob("*.svg"))
        }


def read_sheets(root: Path, design: Design) -> list[Sheet]:
    """The drawing of each sheet with the places of parts and nets of `design` on it."""
    drawn = pictures(root)
    return [
        _read(use, drawn[_plain(use.svg)], design) for use in uses(root) if _plain(use.svg) in drawn
    ]


def _join(a: Box, b: Box) -> Box:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _read(use: Use, picture: Picture, design: Design) -> Sheet:
    reader = SheetReader(use.file, use.path)
    nets = {(p.ref, q.number): q.net for p in design.parts for q in p.pins}
    known = {n.name for n in design.nets} | {n for n in nets.values() if n is not None}
    piece = joins(reader)
    net_of: dict[Point, str] = {}
    named: dict[str, str] = {}
    for pin in reader.pins:
        net = nets.get((pin.ref, pin.number))
        if net is not None:
            net_of[piece.get(pin.at, pin.at)] = net
    for spot, name in reader.names:
        if (net := net_of.get(piece.get(spot, spot))) is not None:
            named.setdefault(name, net)

    def called(name: str) -> str | None:
        plain = name.replace("{slash}", "/")
        return named.get(name) or next((n for n in (plain, f"/{plain}") if n in known), None)

    for spot, name in reader.names:
        root = piece.get(spot, spot)
        if root not in net_of and (net := called(name)):
            net_of[root] = net

    boxes: dict[str, Box] = {}
    order: list[tuple[str, str]] = []
    for item in reader.items:
        if item.kind != "symbol":
            continue
        ref = item.owner.rsplit(" ", 1)[0]
        if ref.startswith("#"):
            continue
        if item.owner not in boxes:
            order.append((ref, item.owner))
        boxes[item.owner] = _join(boxes.get(item.owner, item.box), item.box)
    marks = [Marked(net, [a, b]) for a, b in reader.wires if (net := net_of.get(piece.get(a, a)))]
    for spot, _, box in [*reader.labels, *((s, n, b) for n, s, b in reader.power)]:
        if net := net_of.get(piece.get(spot, spot)):
            marks.append(Marked(net, [], box))
    return Sheet(
        use, picture, [Symbol(ref, boxes[owner]) for ref, owner in order],
        [(p.ref, p.number, p.at) for p in reader.pins], marks,
    )  # fmt: skip


__all__ = ["Marked", "Sheet", "Symbol", "Use", "read_sheets", "uses"]
