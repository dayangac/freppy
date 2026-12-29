from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from ...models import Design, Finding

Box = tuple[float, float, float, float]
Kind = Literal["part", "net", "copper", "edge", "rule", "board"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Marks(Model):
    """Copper to highlight. A segment is x1, y1, x2, y2, width; a disc is x, y, diameter."""

    layer: str | None = None
    segments: list[tuple[float, float, float, float, float]] = []
    discs: list[tuple[float, float, float]] = []
    polygons: list[list[tuple[float, float]]] = []


class PinMove(Model):
    """`on` tells whether the drawn circuit changed or only the copper of the board."""

    ref: str
    pin: str
    before: str | None = None
    after: str | None = None
    on: Literal["circuit", "board"] = "circuit"


class Change(Model):
    """One difference. `name` is the new name, `was` the old one. `box` is in board millimetres."""

    id: str
    kind: Kind
    what: list[str]
    name: str
    was: str | None = None
    lines: list[str] = []
    layer: str | None = None
    before: str | None = None
    after: str | None = None
    pins: list[PinMove] = []
    refs: list[str] = []
    nets: list[str] = []
    box: Box | None = None
    old: list[Marks] = []
    new: list[Marks] = []


class FindingChanges(Model):
    """`not_run` says which free checks did not run, so a short list is not taken for a clean one."""

    new: list[Finding] = []
    gone: list[Finding] = []
    same: list[Finding] = []
    not_run: list[str] = []


class Comparison(Model):
    a: str
    b: str
    changes: list[Change] = []
    notes: list[str] = []
    # Added to every place of the old board, so that a moved sheet lies on the new one.
    shift: tuple[float, float] = (0, 0)
    findings: FindingChanges | None = None


class Pair(Model):
    comparison: Comparison
    before: Design
    after: Design
