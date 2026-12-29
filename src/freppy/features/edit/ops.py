from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ...models import Outline

Refs = Annotated[list[Annotated[str, Field(max_length=80)]], Field(min_length=1, max_length=500)]
Step = Annotated[float, Field(ge=-1000, le=1000)]
Spot = Annotated[float, Field(ge=-10_000, le=10_000)]
Name = Annotated[str, Field(min_length=1, max_length=300)]


class Op(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Move(Op):
    kind: Literal["move"] = "move"
    refs: Refs
    dx: Step = 0
    dy: Step = 0


class Turn(Op):
    """Counter-clockwise, around the middle of what is turned."""

    kind: Literal["turn"] = "turn"
    refs: Refs
    angle: Annotated[float, Field(ge=-360, le=360)] = 90


class Flip(Op):
    kind: Literal["flip"] = "flip"
    refs: Refs


class Lock(Op):
    kind: Literal["lock"] = "lock"
    refs: Refs


class Unlock(Op):
    kind: Literal["unlock"] = "unlock"
    refs: Refs


class Rip(Op):
    """Delete the tracks of a net. It then stays open until it is routed by name or with all."""

    kind: Literal["rip"] = "rip"
    net: Name


class Route(Op):
    """Route a net again from scratch, or without a name all that is open."""

    kind: Literal["route"] = "route"
    net: Name | None = None


class AddHole(Op):
    kind: Literal["add_hole"] = "add_hole"
    x: Spot
    y: Spot
    size: Literal["M2", "M2.5", "M3", "M4", "M5"] = "M3"


class DropHole(Op):
    kind: Literal["drop_hole"] = "drop_hole"
    ref: Name


class Edge(Op):
    """A new board edge. `x, y` is the top left corner of its bounding box."""

    kind: Literal["edge"] = "edge"
    outline: Outline
    x: Spot = 0
    y: Spot = 0


class Pose(Op):
    x: Spot
    y: Spot
    rotation: Annotated[float, Field(ge=-360, le=360)] = 0
    side: Literal["top", "bottom"] = "top"


class Arrange(Op):
    """Put parts at exact places; what a clean-up or a chat does in one step."""

    kind: Literal["arrange"] = "arrange"
    poses: dict[Annotated[str, Field(max_length=80)], Pose] = Field(min_length=1, max_length=500)
    note: Annotated[str, Field(max_length=200)] = ""
    # Lay all tracks of these parts anew, except nets that join only locked parts.
    fresh: bool = False


AnyOp = Annotated[
    Move | Turn | Flip | Lock | Unlock | Rip | Route | AddHole | DropHole | Edge | Arrange,
    Field(discriminator="kind"),
]
OPS: TypeAdapter[Any] = TypeAdapter(AnyOp)


# A list after a change: ranges of the old list that stay, and new items.
Splice = list[Annotated[tuple[int, int], Field(strict=False)] | dict[str, Any]]


class Change(BaseModel):
    """What one operation did to the board, so that it can be done again without a router."""

    model_config = ConfigDict(extra="forbid")

    parts: Splice | None = None
    nets: Splice | None = None
    pads: Splice | None = None
    tracks: Splice | None = None
    vias: Splice | None = None
    zones: Splice | None = None
    copper: Splice | None = None
    outline: list[list[tuple[float, float]]] | None = None
    locked: list[str] | None = None
    open: list[str] | None = None
    poured: bool | None = None
    stale: bool | None = None
    kicad: list[dict] | None = None


class Entry(BaseModel):
    """One line of the journal."""

    model_config = ConfigDict(extra="forbid")

    op: AnyOp
    change: Change
    says: str = ""

