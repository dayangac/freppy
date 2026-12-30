from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MODS = "https://modsproject.org/"
READ = "read 2026-12-29"
_SOURCE = "https://gitlab.fabcloud.org/pub/project/mods/-/blob/master"
DEFAULTS = f"{_SOURCE}/modules/defaults/PCB%20defaults.js, {READ}"
VBIT = f"{_SOURCE}/modules/defaults/vbit%20calculator.js, {READ}"
RASTER = f"{_SOURCE}/modules/processes/mill%20raster/2D.js, {READ}"
GCODE = f"{_SOURCE}/modules/path/formats/g-code.js, {READ}"
CUT = f"{_SOURCE}/modules/processes/cut/raster.js, {READ}"
SRM20 = f"https://www.rolanddga.com/products/3d/srm-20-small-milling-machine, {READ}"
KYOCERA = (
    f"https://www.kyoceraprecisiontools.com/pcb/end-mills/pcb_end_mills_series1660.html, {READ}"
)
THIN_COPPER = 0.035
USUAL = (0.4, 3.2)
# mm/s for each mm of diameter: the 2 mm/s that mods starts with for 10 mil.
GENTLE = 2 / 0.254
OWN = "chosen for freppy, no published source"


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Tool(Form):
    """A flat end mill of `diameter`, or a V-bit with a flat `diameter` at its tip.

    `length` is how deep the tool can cut."""

    name: str = Field(max_length=60)
    kind: Literal["flat", "vbit"] = "flat"
    diameter: float = Field(ge=0.0, le=6.35)
    angle: float = Field(0, ge=0, lt=170)
    length: float | None = Field(None, gt=0, le=50)
    source: str = ""

    @model_validator(mode="after")
    def _shape(self) -> Tool:
        if self.kind == "flat" and self.diameter < 0.05:
            raise ValueError("a flat tool needs a diameter of 0.05 mm or more")
        if self.kind == "vbit" and not 5 <= self.angle:
            raise ValueError("a V-bit needs the full angle of its tip, 5 degrees or more")
        return self

    @property
    def reach(self) -> float:
        return self.length or 3 * self.diameter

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
    "1/32": Tool(
        name='1/32" flat',
        diameter=0.0312 * 25.4,
        length=2.36,
        source=f"{DEFAULTS}; cutting length 2.36 mm of a 0.80 mm end mill: {KYOCERA}",
    ),
    "1/16": Tool(name='1/16" flat', diameter=0.0625 * 25.4, source=DEFAULTS),
}


def parse_tool(text: str, table: dict[str, Tool], length: float | None = None) -> str | Tool:
    """A tool by its key, a flat one as its diameter in mm, or a V-bit as v<angle>/<tip in mm>.

    `length` replaces the cutting length."""
    if text in table:
        return table[text].model_copy(update={"length": length}) if length else text
    try:
        angle, size = map(float, text[1:].split("/")) if text.startswith("v") else (0, float(text))
    except ValueError:
        raise ValueError(
            f"unknown tool {text!r}; known: {', '.join(table)}, or a diameter such as 0.3, or a "
            "V-bit such as v30/0.1"
        ) from None
    if angle:
        name, kind = f"{angle:g}° V-bit, {size:g} tip", "vbit"
    else:
        name, kind = f"{size:g} mm flat", "flat"
    if not (0 if angle else 0.05) <= size <= 6.35:
        raise ValueError(f"a tool must be 0.05 to 6.35 mm wide, not {size:g}")
    return Tool(name=name, kind=kind, diameter=size, angle=angle, length=length)


def _short(value: float) -> str:
    """Rounded down, so that the shown limit is itself allowed."""
    digits = 3 if value < 1 else 2 if value < 10 else 0
    return f"{math.floor(value * 10**digits + 1e-9) / 10**digits:g}"


def plain_error(error: ValueError) -> str:
    if not isinstance(error, ValidationError):
        return str(error)
    out = []
    for e in error.errors():
        where = ".".join(str(x) for x in e["loc"])
        text = e["msg"].removeprefix("Value error, ")
        out.append(text if e["type"] == "value_error" else f"{where}: {text}")
    return "; ".join(out)


def make_setup(**values: Any) -> Setup:
    try:
        return Setup(**values)
    except ValidationError as error:
        raise ValueError(plain_error(error)) from None


class Setup(Form):
    """Millimetres, and millimetres per second. Depths are positive and count downwards."""

    # The limits below refuse these with the allowed range.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=True)

    machine: str = "srm-20"
    tool: str | Tool = "1/64"
    cutter: str | Tool = "1/32"
    passes: int = 4
    stepover: float = 0.5
    depth: float = 0.1016
    copper: float = THIN_COPPER
    uneven: float | None = None
    bite: float = 0
    hole_step: float | None = None
    cut_step: float | None = None
    below: float = 0.2
    tabs: int = 4
    tab_width: float = 1.5
    tab_height: float = 0.5
    feed: float | None = None
    plunge: float | None = None
    spindle: int | None = None
    lift: float = 2.0
    thickness: float | None = None
    travel: float | None = None
    dpi: int = 1000
    sides: list[str] | None = Field(None, max_length=2)

    @model_validator(mode="after")
    def _known(self) -> Setup:
        if self.machine not in MACHINES:
            raise ValueError(f"unknown machine {self.machine!r}; known: {', '.join(MACHINES)}")
        for name, table in (("tool", TRACE_TOOLS), ("cutter", CUT_TOOLS)):
            value = getattr(self, name)
            if isinstance(value, str) and value not in table:
                raise ValueError(f"unknown {name} {value!r}; known: {', '.join(table)}")
        if self.spindle is not None and self.place.writes == "rml":
            raise ValueError("the SRM-20 takes its spindle speed from VPanel, so set it there")
        for name, (low, high, unit, title) in self.limits().items():
            value = getattr(self, name)
            # Written so that nan fails too.
            if value is not None and not low <= value <= high:
                raise ValueError(
                    f"{title} must be {low:g} to {_short(high)}{unit and ' ' + unit}, not {value:g}"
                )
        if self.cut_tool.kind != "flat":
            raise ValueError("holes and outline need a flat end mill")
        if self.bite >= self.trace_tool.width(self.depth) / 2:
            raise ValueError("bite must be less than half the width of the cut")
        return self

    def limits(self) -> dict[str, tuple[float, float, str, str]]:
        """Lowest and highest value, unit and name of each setting, for the chosen tools."""
        trace, cut = self.trace_tool, self.cut_tool
        most = min(
            self.fastest(t) for t in ((trace, cut) if self.place.kind == "mill" else (trace,))
        )
        step = min(cut.diameter, 3)
        deepest = min(trace.diameter, 1) if trace.kind == "flat" else 1
        return {
            "passes": (1, 20, "", "the number of passes"),
            "stepover": (0.1, 1, "", "the stepover"),
            "copper": (0.005, min(0.2, deepest), "mm", "the copper thickness"),
            "uneven": (0, 5, "mm", "the unevenness"),
            "depth": (self.copper, deepest, "mm",
                      f"the trace depth with this tool ({trace.name})"),
            "bite": (0, 0.2, "mm", "the cut into tracks"),
            "hole_step": (0.01, step, "mm", f"the hole step with this cutter ({cut.name})"),
            "cut_step": (0.01, step, "mm", f"the outline step with this cutter ({cut.name})"),
            "below": (0, 1, "mm", "the depth below the board"),
            "tabs": (0, 20, "", "the number of tabs"),
            "tab_width": (0.5, 10, "mm", "the width of a tab"),
            "tab_height": (0.1, 3, "mm", "the height of a tab"),
            "feed": (0.1, most, "mm/s", "the feed with these tools"),
            "plunge": (0.1, most, "mm/s", "the plunge speed with these tools"),
            "spindle": (1000, 60000, "rpm", "the spindle speed"),
            "lift": (0.5, 20, "mm", "the lift above the board"),
            "thickness": (0.1, 20, "mm", "the board thickness"),
            "travel": (5, 500, "mm", "the up and down travel of the machine"),
            "dpi": (100, 4000, "", "the resolution of the pictures"),
        }  # fmt: skip

    def fastest(self, tool: Tool) -> float:
        """Highest feed for a tool, in mm/s."""
        return min(self.place.most, 10 if tool.kind == "vbit" else 20 * tool.diameter)

    def step(self, job: Literal["holes", "outline"]) -> float:
        """Depth of one pass. Thinner cutters take smaller steps in the same proportion."""
        size = self.cut_tool.diameter
        if job == "holes":
            return min(0.254, 0.325 * size) if self.hole_step is None else self.hole_step
        return min(0.6096, 0.77 * size) if self.cut_step is None else self.cut_step

    @property
    def trace_tool(self) -> Tool:
        return TRACE_TOOLS[self.tool] if isinstance(self.tool, str) else self.tool

    @property
    def cut_tool(self) -> Tool:
        return CUT_TOOLS[self.cutter] if isinstance(self.cutter, str) else self.cutter

    @property
    def place(self) -> Place:
        return MACHINES[self.machine]

    def speed(self, name: Literal["feed", "plunge", "spindle"], tool: Tool | None = None) -> float:
        value = getattr(self, name)
        if value is not None:
            return value
        start = getattr(self.place, name)
        fine = tool and name != "spindle" and tool.kind == "flat" and tool.diameter < 0.39
        return min(start, GENTLE * tool.diameter) if fine else start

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
    most: float = 30
    travel: float = 40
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
        feed=4, plunge=4, fast=30, spindle=0, travel=60.5,
        source=f"feed and plunge 4 mm/s: {DEFAULTS}; travel 203.2 x 152.4 x 60.5 mm and 30 mm/s fast moves: {SRM20}",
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
    "copper": f"0.035 mm, the usual foil of 1 oz: {OWN}",
    "hole_step": f"0.010 in with the 1/32 in tool: {DEFAULTS}",
    "cut_step": f"0.024 in with the 1/32 in tool: {DEFAULTS}",
    "below": f"cuts this far into the bed: {OWN}",
    "limits": f"steps up to the width of the cutter, feeds up to 20 widths a second and 30 mm/s, "
    f"cutting length of 3 widths and 40 mm travel if nothing else is known: {OWN}",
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
