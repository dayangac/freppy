from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MODS = "https://modsproject.org/"
READ = "read 2026-12-29"
_SOURCE = "https://gitlab.fabcloud.org/pub/project/mods/-/blob/master"
DEFAULTS = f"{_SOURCE}/modules/defaults/PCB%20defaults.js, {READ}"
VBIT = f"{_SOURCE}/modules/defaults/vbit%20calculator.js, {READ}"
RASTER = f"{_SOURCE}/modules/processes/mill%20raster/2D.js, {READ}"
GCODE = f"{_SOURCE}/modules/path/formats/g-code.js, {READ}"
CUT = f"{_SOURCE}/modules/processes/cut/raster.js, {READ}"
SRM20 = f"https://www.rolanddga.com/products/3d/srm-20-small-milling-machine, {READ}"
OWN = "chosen for freppy, no published source"


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Tool(Form):
    """A flat end mill of `diameter`, or a V-bit with a flat `diameter` at its tip."""

    name: str = Field(max_length=60)
    kind: Literal["flat", "vbit"] = "flat"
    diameter: float = Field(ge=0.0, le=6.35)
    angle: float = Field(0, ge=0, lt=170)
    source: str = ""

    @model_validator(mode="after")
    def _shape(self) -> Tool:
        if self.kind == "flat" and self.diameter < 0.05:
            raise ValueError("a flat tool needs a diameter of 0.05 mm or more")
        if self.kind == "vbit" and not 5 <= self.angle:
            raise ValueError("a V-bit needs the full angle of its tip, 5 degrees or more")
        return self

    def width(self, depth: float) -> float:
        """Width of the cut at the surface when the tip is `depth` below it."""
        if depth <= 0:
            return 0.0
        if self.kind == "flat":
            return self.diameter
        return self.diameter + 2 * depth * math.tan(math.radians(self.angle / 2))


TRACE_TOOLS = {
    "1/64": Tool(name='1/64" flat', diameter=0.0156 * 25.4, source=DEFAULTS),
    "10mil": Tool(name="10 mil flat", diameter=0.254, source=DEFAULTS),
    "v60": Tool(name="60° V-bit, 0.254 tip", kind="vbit", diameter=0.254, angle=60, source=DEFAULTS),
    "v40": Tool(name="40° V-bit, 0.127 tip", kind="vbit", diameter=0.127, angle=40, source=DEFAULTS),
    "v30": Tool(name="30° V-bit, 0.1 tip", kind="vbit", diameter=0.1, angle=30, source=VBIT),
    "laser": Tool(name="laser beam, 0.254 wide", diameter=0.254, source=CUT),
}  # fmt: skip
CUT_TOOLS = {
    "1/32": Tool(name='1/32" flat', diameter=0.0312 * 25.4, source=DEFAULTS),
    "1/16": Tool(name='1/16" flat', diameter=0.0625 * 25.4, source=DEFAULTS),
}


def parse_tool(text: str, table: dict[str, Tool]) -> str | Tool:
    """A tool by its key, a flat one as its diameter in mm, or a V-bit as v<angle>/<tip in mm>."""
    if text in table:
        return text
    try:
        if text.startswith("v"):
            angle, tip = text[1:].split("/")
            return Tool(name=f"{angle}° V-bit, {tip} tip", kind="vbit", diameter=tip, angle=angle)
        return Tool(name=f"{text} mm flat", diameter=text)
    except ValueError:
        raise ValueError(
            f"unknown tool {text!r}; known: {', '.join(table)}, or a diameter such as 0.3, or a "
            "V-bit such as v30/0.1"
        ) from None


class Setup(Form):
    """Millimetres, and millimetres per second. Depths are positive and count downwards."""

    machine: str = "srm-20"
    tool: str | Tool = "1/64"
    cutter: str | Tool = "1/32"
    passes: int = Field(4, ge=1, le=20)
    stepover: float = Field(0.5, gt=0, le=1)
    depth: float = Field(0.1016, gt=0, le=1)
    bite: float = Field(0, ge=0, le=0.2)
    hole_step: float = Field(0.254, gt=0, le=3)
    cut_step: float = Field(0.6096, gt=0, le=3)
    below: float = Field(0.2, ge=0, le=2)
    tabs: int = Field(4, ge=0, le=20)
    tab_width: float = Field(1.5, gt=0, le=10)
    tab_height: float = Field(0.5, gt=0, le=3)
    feed: float | None = Field(None, gt=0, le=100)
    plunge: float | None = Field(None, gt=0, le=100)
    spindle: int | None = Field(None, ge=0, le=60_000)
    lift: float = Field(2.0, ge=0.5, le=20)
    dpi: int = Field(1000, ge=100, le=4000)
    sides: list[str] | None = Field(None, max_length=2)

    @model_validator(mode="after")
    def _known(self) -> Setup:
        if self.machine not in MACHINES:
            raise ValueError(f"unknown machine {self.machine!r}; known: {', '.join(MACHINES)}")
        for name, table in (("tool", TRACE_TOOLS), ("cutter", CUT_TOOLS)):
            value = getattr(self, name)
            if isinstance(value, str) and value not in table:
                raise ValueError(f"unknown {name} {value!r}; known: {', '.join(table)}")
        if self.cut_tool.kind != "flat":
            raise ValueError("holes and outline need a flat end mill")
        if self.bite >= self.trace_tool.width(self.depth) / 2:
            raise ValueError("bite must be less than half the width of the cut")
        return self

    @property
    def trace_tool(self) -> Tool:
        return TRACE_TOOLS[self.tool] if isinstance(self.tool, str) else self.tool

    @property
    def cut_tool(self) -> Tool:
        return CUT_TOOLS[self.cutter] if isinstance(self.cutter, str) else self.cutter

    @property
    def place(self) -> Place:
        return MACHINES[self.machine]

    def speed(self, name: Literal["feed", "plunge", "spindle"]) -> float:
        value = getattr(self, name)
        return getattr(self.place, name) if value is None else value

    def margin(self) -> float:
        """Room around the board, so that every cut and every picture has the same corner."""
        width = self.trace_tool.width(self.depth)
        most = width * (1 + (self.passes - 1) * self.stepover)
        return math.ceil(2 * max(2.0, self.cut_tool.diameter + 0.5, most + 0.3)) / 2


class Place(Form):
    """A machine that somebody makes a board on, and its program in mods.

    `presets` says that the program has the buttons of the module `PCB defaults`."""

    title: str
    kind: Literal["mill", "laser"]
    program: str
    writes: Literal["rml", "gcode"] | None = None
    presets: bool = False
    size: tuple[float, float] | None = None
    feed: float = 2.5
    plunge: float = 2.5
    fast: float = 10
    spindle: int = 11000
    profile: str = "mill-1-64"
    source: str = ""


def _mods(title: str, program: str, kind: str = "mill", presets: bool = False) -> Place:
    profile = "mill-1-64" if kind == "mill" else "fiber-laser"
    program = f"programs/machines/{program}"
    return Place(title=title, kind=kind, program=program, profile=profile, presets=presets)


MACHINES: dict[str, Place] = {
    "srm-20": Place(
        title="Roland SRM-20", kind="mill", presets=True, writes="rml", size=(203.2, 152.4),
        program="programs/machines/Roland/SRM-20 mill/mill 2D PCB",
        feed=4, plunge=4, fast=30, spindle=0,
        source=f"feed and plunge 4 mm/s: {DEFAULTS}; travel and 30 mm/s fast moves: {SRM20}",
    ),
    "grbl": Place(
        title="GRBL mill (G-code)", kind="mill", presets=True, writes="gcode",
        program="programs/machines/G-code/mill 2D PCB",
        source=f"feed and plunge 2.5 mm/s, 11000 rpm, 2 mm lift: {GCODE}; "
        f"fast moves 10 mm/s for the time estimate only: {OWN}",
    ),
    "mdx": _mods("Roland MDX", "Roland/MDX mill/PCB", presets=True),
    "imodela": _mods("Roland iModela", "Roland/iModela mill/PCB", presets=True),
    "carvera": _mods("Makera Carvera, clamps", "Carvera/mill 2D PCB clamp"),
    "carvera-tape": _mods("Makera Carvera, tape", "Carvera/mill 2D PCB tape"),
    "carvera-air": _mods("Makera Carvera Air", "Carvera Air/PCB"),
    "makera-z1": _mods("Makera Z1", "Makera Z1/mill 2D pcb"),
    "nomad": _mods("Carbide Nomad", "Carbide Nomad/PCB", presets=True),
    "bantam": _mods("Bantam Tools, Othermill", "Othermill-Bantam Tools/PCB", presets=True),
    "shopbot": _mods("ShopBot", "ShopBot/mill 2D PCB", presets=True),
    "laser": _mods("Laser cutter (G-code)", "Generic laser cutter/cut", "laser"),
    "epilog": _mods("Epilog laser", "Epilog/cut", "laser"),
    "trotec": _mods("Trotec laser", "Trotec/cut", "laser"),
}  # fmt: skip

SOURCES = {
    "passes": f"4 offsets, half a width apart: {RASTER}",
    "depth": f"0.004 in: {DEFAULTS}",
    "hole_step": f"0.010 in with the 1/32 in tool: {DEFAULTS}",
    "cut_step": f"0.024 in with the 1/32 in tool: {DEFAULTS}",
    "below": f"cuts this far into the bed: {OWN}",
    "tabs": OWN,
    "lift": GCODE,
    "dpi": f"mods draws its own SVG boards at 1000 dpi for this mill: {_SOURCE}/programs/machines/"
    f"Roland/SRM-20%20mill/mill%202D%20PCB, {READ}",
    "laser": f"cut width 0.010 in: {CUT}",
}


def mods_link(program: str, base: str = MODS) -> str:
    """The address that opens a program, as the README of mods describes it."""
    from urllib.parse import quote, urlsplit

    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ValueError("the mods address must be like https://localhost:8081/")
    return f"{base.rstrip('/')}/?program={quote(program).replace('%20', '+')}"
