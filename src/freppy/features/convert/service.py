from __future__ import annotations

import math
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...models import Model, Pad
from ...parts import outline as o
from ...parts import use_project
from .checks import Check, check
from .compare import Proof, compare
from .errors import ConvertError
from .formats import FORMATS, write
from .lands import Land, hole_of, land_of, lands_of
from .model import Component, Output
from .prove import prove
from .shelf import Shelf
from .sources import KICAD_LICENCE, installed, open_file, placed, read_part
from .writers.svg import hole_path, line_path, pad_path

if TYPE_CHECKING:
    from ...engine import Engine


class Ref(BaseModel):
    """One part: `source` from the search, or a dropped `file` or a `design` with the part in it."""

    model_config = ConfigDict(extra="forbid")

    source: str | None = Field(None, max_length=300)
    file: str | None = Field(None, max_length=40)
    design: str | None = Field(None, max_length=1000)
    part: str | None = Field(None, max_length=300)

    @model_validator(mode="after")
    def _one(self) -> Ref:
        if sum(v is not None for v in (self.source, self.file, self.design)) != 1:
            raise ValueError("name one part: source, file or design")
        return self


class PadRow(Model):
    number: str
    name: str = ""
    x: float
    y: float
    width: float
    height: float
    shape: str
    side: str
    drill: str = ""


class Shape(Model):
    """One filled path of a picture, in millimetres, y down."""

    pad: str
    side: str
    path: str


class Picture(Model):
    box: tuple[float, float, float, float]
    copper: list[Shape]
    holes: list[Shape]
    silk: list[tuple[str, float]]
    courtyard: str = ""


class Written(Model):
    id: str
    label: str
    language: str


class PartView(Model):
    name: str
    origin: str
    source: str
    description: str = ""
    mpn: str | None = None
    pads: list[PadRow]
    figure: list[Pad]
    pin_names: dict[str, str]
    picture: Picture
    warnings: list[str]
    lost: list[str]
    checks: list[Check]
    unproven: str = ""
    licence: str = ""
    formats: list[Written]


class Converted(Model):
    output: Output
    proof: Proof


class Comparison(Model):
    proof: Proof
    a: PartView
    b: PartView


class FileView(Model):
    file: str
    name: str
    kind: str
    parts: list[str]


def _number(value: float) -> float:
    return round(value, 4) + 0.0


def _row(pad: Pad, names: dict[str, str]) -> PadRow:
    land, hole = land_of(pad), hole_of(pad)
    x, y = (pad.x, pad.y) if land.regions else land.centre
    width, height = pad.width, pad.height
    if pad.polygons:
        x0, y0, x1, y1 = o.box([p for r in land.regions or () for q in r for p in q] or
                               [p for q in pad.polygons for p in q])  # fmt: skip
        x, y, width, height = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0
    size = ""
    if hole:
        size = f"{_number(hole.width):g}"
        size += "" if hole.round else f" x {_number(hole.height):g}"
        size += "" if pad.plated else ", not plated"
    side = "front" if land.sides == {"F"} else "back" if land.sides == {"B"} else (
        "both" if land.sides else "hole" if hole else "no copper")  # fmt: skip
    return PadRow(
        number=pad.number, name=names.get(pad.number, ""), x=_number(x), y=_number(y),
        width=_number(width), height=_number(height), shape=pad.shape, side=side, drill=size,
    )  # fmt: skip


def picture(part: Component) -> Picture:
    shape = part.shape
    copper, holes, points = [], [], list(shape.courtyard)
    for pad in shape.pads:
        land = land_of(pad)
        points += [p for r in land.regions for q in r for p in q]
        for side in sorted(land.sides):
            copper.append(Shape(pad=pad.number, side=side, path=pad_path(pad)))
        if land.hole:
            points += land.hole.loop
            holes.append(Shape(pad=pad.number, side="", path=hole_path(land.hole)))
    silk = [(line_path(m.points, m.closed), m.width) for m in part.marks if m.layer == "silk"]
    points += [p for m in part.marks if m.layer == "silk" for p in m.points]
    x0, y0, x1, y1 = o.box(points)
    room = max(0.3, 0.04 * max(x1 - x0, y1 - y0))
    return Picture(
        box=(x0 - room, y0 - room, x1 + room, y1 + room), copper=copper, holes=holes, silk=silk,
        courtyard=line_path(shape.courtyard) if shape.courtyard else "",
    )  # fmt: skip


def view(part: Component, symbol: str | None = None) -> PartView:
    from ...author.symbols import SymbolError, load_symbol

    try:
        found = load_symbol(symbol) if symbol else None
    except SymbolError as e:
        raise ConvertError(str(e)) from None
    shape = part.shape
    return PartView(
        name=shape.name, origin=part.origin, source=shape.source, description=part.description,
        mpn=shape.mpn, pads=[_row(p, shape.pin_names) for p in shape.pads], figure=shape.pads,
        pin_names=shape.pin_names, picture=picture(part),
        warnings=shape.warnings, lost=part.lost, checks=check(part, found), unproven=part.unproven,
        licence=KICAD_LICENCE if part.origin == "KiCad library" else "",
        formats=[Written(id=f.id, label=f.label, language=f.language) for f in FORMATS.values()],
    )  # fmt: skip


def convert(part: Component, name: str) -> Converted:
    output = write(part, name)
    return Converted(output=output, proof=finite(prove(part, output)))


def finite(proof: Proof) -> Proof:
    """JSON has no infinity; the pad's problem says what is missing."""

    def number(v: float | None) -> float | None:
        return None if v is None or not math.isfinite(v) else _round(v)

    for row in proof.pads:
        if not math.isfinite(row.worst):
            row.problem = row.problem or "copper or hole is missing"
        row.copper, row.hole = number(row.copper), number(row.hole)
    proof.largest = number(proof.largest) or 0.0
    return proof


def _round(value: float) -> float:
    return round(value, 6) + 0.0


def _placed(part: Component) -> list[Land]:
    return [x for x in lands_of(part.shape) if x.sides or x.hole]


def differ(a: Component, b: Component) -> Comparison:
    proof = finite(compare(_placed(a), _placed(b), "outline comparison", openings=False))
    return Comparison(proof=proof, a=view(a), b=view(b))


class Desk:
    """What the page, the command line and the chat share."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.shelf = Shelf(engine.root)
        use_project(engine.root)

    def add(self, content: bytes, name: str) -> FileView:
        opened = open_file(content, name)
        key = self.shelf.put(content, name)
        return FileView(file=key, name=name[:200], kind=opened.kind, parts=opened.parts)

    def part(self, ref: Ref) -> Component:
        if ref.source is not None:
            return installed(ref.source)
        if ref.design is not None:
            design = self.engine.modules.load(self.engine.resolve_design(ref.design))
            return placed(design, ref.part, ref.design)
        content, name = self.shelf.get(ref.file or "")
        return read_part(open_file(content, name), ref.part)

    def view(self, ref: Ref, symbol: str | None = None) -> PartView:
        return view(self.part(ref), symbol)

    def convert(self, ref: Ref, name: str) -> Converted:
        return convert(self.part(ref), name)

    def compare(self, a: Ref, b: Ref) -> Comparison:
        return differ(self.part(a), self.part(b))

    def save(self, ref: Ref, name: str, replace: bool = False, confirmed: bool = False) -> str:
        return self.shelf.save(self.part(ref), name, replace=replace, confirmed=confirmed)
