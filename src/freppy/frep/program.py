from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from freppy.models import Design

from .boxes import close_pairs, gap
from .nodes import Polygon

Point = tuple[float, float]
Size = Annotated[float, Field(gt=0, le=2000)]
Distance = Annotated[float, Field(ge=0, le=2000)]
MAX_PARTS = 200


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class PadSpec(Spec):
    """A pad relative to the part origin, y down, as seen from the top.

    Fields mean what they mean on `models.Pad`: `polygons`, when set, replaces width and height
    as the copper, and like `drill_offset` is in the pad's own frame. An empty `pin` is a pad
    that no net can name, such as a mounting hole.
    """

    pin: str
    x: float
    y: float
    width: Size
    height: Size
    rotation: float = 0
    shape: Literal["rect", "circle", "oval", "roundrect", "trapezoid", "custom"] = "rect"
    corner: Distance = 0
    drill: Size | None = None
    drill_height: Size | None = None
    drill_offset: Point = (0, 0)
    plated: bool = True
    polygons: list[list[Point]] = []

    @model_validator(mode="after")
    def _closed(self) -> PadSpec:
        if any(len(loop) < 3 for loop in self.polygons):
            raise ValueError("a pad polygon needs at least three points")
        if self.shape in ("trapezoid", "custom") and not self.polygons:
            raise ValueError(f"a {self.shape} pad needs polygons")
        return self


class PartSpec(Spec):
    """The space a part takes up is its `courtyard` outline plus any pad outside it.

    Without a courtyard it is one rectangle around the pads and `body`, a width and height
    centred on the origin.
    """

    ref: str = Field(min_length=1)
    value: str = ""
    footprint: str | None = None
    pads: list[PadSpec] = Field(min_length=1)
    body: tuple[Size, Size] | None = None
    courtyard: list[Point] = []
    rotations: list[float] = Field(default=[0, 90, 180, 270], min_length=1)
    overhang: bool = False


class BoardSize(Spec):
    width: Size
    height: Size


class Near(Spec):
    """Keep two things within a distance. Name a part (`U1`) or a pin (`U1.8`)."""

    kind: Literal["near"] = "near"
    a: str
    b: str
    within: Distance


class Align(Spec):
    """Put part origins in one row (same y) or one column (same x)."""

    kind: Literal["align"] = "align"
    parts: list[str] = Field(min_length=2)
    along: Literal["row", "column"]
    ordered: bool = Field(False, description="Left to right, or top to bottom, as listed")


class Edge(Spec):
    """Keep a part's body within a distance of one side of the board's bounding box."""

    kind: Literal["edge"] = "edge"
    part: str
    edge: Literal["left", "right", "top", "bottom"]
    within: Distance = 1.0


class Side(Spec):
    kind: Literal["side"] = "side"
    part: str
    side: Literal["top", "bottom"]


class KeepApart(Spec):
    """Keep at least this much space between two bodies."""

    kind: Literal["keep_apart"] = "keep_apart"
    a: str
    b: str
    distance: Distance


class Group(Spec):
    """Keep every pair of these part origins within a distance."""

    kind: Literal["group"] = "group"
    parts: list[str] = Field(min_length=2)
    within: Distance


class Fixed(Spec):
    kind: Literal["fixed"] = "fixed"
    part: str
    x: float
    y: float
    rotation: float = 0


Constraint = Annotated[
    Near | Align | Edge | Side | KeepApart | Group | Fixed, Field(discriminator="kind")
]


class BoardProgram(Spec):
    """What a board should be. It states intent; `solve` finds the coordinates.

    Millimetres, y down. A `BoardSize` outline has its top left corner at (0, 0). Nets map a
    name to pins written as `R1.1`.
    """

    name: str = "board"
    outline: BoardSize | list[Point]
    cutouts: list[list[Point]] = []
    parts: list[PartSpec] = Field(min_length=1, max_length=MAX_PARTS)
    nets: dict[str, list[str]] = {}
    constraints: list[Constraint] = []
    clearance: Distance = 0.2
    edge_clearance: Distance = 0.3
    spacing: Distance = 0.25
    grid: Annotated[float, Field(gt=0, le=5)] = 0.1
    seed: Annotated[int, Field(ge=0)] = 0
    starts: Annotated[int, Field(ge=1, le=128)] = 16

    def locate(self, name: str) -> tuple[str, str | None]:
        """Split `U1.8` into part and pin; a bare part name has no pin."""
        refs = {p.ref: p for p in self.parts}
        if name in refs:
            return name, None
        ref, _, pin = name.rpartition(".")
        if ref not in refs:
            raise ValueError(f"{name!r} does not name a part or pin on this board")
        if not pin or all(p.pin != pin for p in refs[ref].pads):
            raise ValueError(f"part {ref!r} has no pin {pin!r}")
        return ref, pin

    @model_validator(mode="after")
    def _names_exist(self) -> BoardProgram:
        refs = [p.ref for p in self.parts]
        if len(set(refs)) != len(refs):
            raise ValueError("part refs must be unique")
        for loop in [*self.cutouts, *([self.outline] if isinstance(self.outline, list) else [])]:
            if len(loop) < 3:
                raise ValueError("an outline or cutout needs at least three points")
        for part in self.parts:
            if part.courtyard and _crosses_itself(part.courtyard):
                raise ValueError(f"the courtyard of {part.ref!r} is not a simple outline")
        _check_loops(self)
        owner: dict[tuple[str, str | None], str] = {}
        for net, pins in self.nets.items():
            if not net:
                raise ValueError("a net needs a name")
            for name in pins:
                where = self.locate(name)
                if where[1] is None:
                    raise ValueError(f"net {net!r} must name a pin, not the whole part {name!r}")
                if owner.setdefault(where, net) != net:
                    raise ValueError(f"pin {name!r} is on both {owner[where]!r} and {net!r}")
        fixed, sides = set(), {}
        for c in self.constraints:
            if isinstance(c, Near):
                if self.locate(c.a)[0] == self.locate(c.b)[0]:
                    raise ValueError(f"near needs two different parts, got {c.a!r} and {c.b!r}")
                continue
            names = [c.a, c.b] if isinstance(c, KeepApart) else getattr(c, "parts", None)
            for name in names or [c.part]:
                if name not in refs:
                    raise ValueError(f"{c.kind} names unknown part {name!r}")
            if names and len(set(names)) != len(names):
                raise ValueError(f"{c.kind} repeats a part")
            if isinstance(c, Fixed):
                if c.part in fixed:
                    raise ValueError(f"part {c.part!r} is fixed twice")
                fixed.add(c.part)
            if isinstance(c, Side) and sides.setdefault(c.part, c.side) != c.side:
                raise ValueError(f"part {c.part!r} is on both sides")
        return self


def _crosses_itself(loop: list[Point]) -> bool:
    return len(loop) < 3 or _touching([tuple(loop)])


def _touching(loops: list[tuple[Point, ...]]) -> bool:
    """Whether any two edges meet that are not neighbours in one loop."""
    shape = Polygon(tuple(loops))
    edges = shape.edge_boxes
    follows = {}
    start = 0
    for loop in shape.loops:
        n = len(loop)
        follows |= {start + k: start + (k + 1) % n for k in range(n)}
        start += n
    i, j = close_pairs(edges.bounds(), 0.0)
    touching = gap(edges[i], edges[j]).value <= 0
    pairs = zip(i[touching].tolist(), j[touching].tolist(), strict=True)
    return any(follows[a] != b and follows[b] != a for a, b in pairs)


def _check_loops(program: BoardProgram) -> None:
    """Even-odd filling is only the intended shape when loops nest once and never cross."""
    if isinstance(program.outline, BoardSize):
        w, h = program.outline.width, program.outline.height
        outer = [(0, 0), (w, 0), (w, h), (0, h)]
    else:
        outer = program.outline
    loops = [Polygon((tuple(loop),)) for loop in (outer, *program.cutouts)]
    if _touching([p.loops[0] for p in loops]):
        raise ValueError("the outline or a cutout crosses or touches itself or another loop")
    for k, cut in enumerate(loops[1:], 1):
        x, y = cut.loops[0][0]
        if not loops[0].contains(x, y):
            raise ValueError("a cutout must lie inside the outline")
        if any(p.contains(x, y) for n, p in enumerate(loops[1:], 1) if n != k):
            raise ValueError("cutouts must not overlap")


class Violation(Spec):
    """One reason a layout is not legal. `amount` is how far off it is, in millimetres."""

    kind: str
    parts: list[str]
    message: str
    amount: float = 0
    constraint: int | None = None


class SolveResult(Spec):
    ok: bool
    design: Design
    violations: list[Violation] = []
    wirelength: float = 0
    starts: int = 0
    legal_starts: int = 0
    seconds: float = 0
    note: str = ""


class PlacementError(Exception):
    """No legal layout. `result` holds the closest attempt and everything wrong with it."""

    def __init__(self, result: SolveResult):
        self.result = result
        reasons = "; ".join(v.message for v in result.violations[:5])
        super().__init__(f"{result.note} {reasons}".strip())

    def __reduce__(self):
        return type(self), (self.result,)
