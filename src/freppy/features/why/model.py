from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ...models import Design, Finding, Machine, Outline

SECONDS = 60
Kind = Literal[
    "room", "edge", "hole", "area", "part", "track", "crossing", "width", "search", "several", "circuit",
    "rule",
]  # fmt: skip
Way = Literal["again", "move", "swap", "arrange", "larger", "thinner", "layer"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Pin(Model):
    ref: str
    pin: str


class Cause(Model):
    """One thing that kept the board from being finished. `x, y` is where to look."""

    kind: Kind
    title: str
    detail: str = ""
    net: str = ""
    a: Pin | None = None
    b: Pin | None = None
    refs: list[str] = []
    nets: list[str] = []
    x: float | None = None
    y: float | None = None


class Offer(Model):
    """A change that was tried. Our checks and KiCad's DRC accepted the whole board."""

    id: str
    way: Way
    title: str
    costs: list[str] = []
    # A limit or a wish of the user that this gives up, in words.
    gives_up: list[str] = []
    price: float = 0
    links: int = 0
    refs: list[str] = []
    outline: dict[str, Any] | None = None
    layers: int | None = None
    # When it was found, in seconds after the start.
    after: float = 0


class Report(Model):
    causes: list[Cause] = []
    offers: list[Offer] = []
    # How many changes of each kind were tried, and how many KiCad refused after our checks passed.
    tried: dict[str, int] = {}
    refused: int = 0
    notes: list[str] = []
    seconds: float = 0
    done: bool = False


class Case(Model):
    """All that the worker needs to know about one board."""

    kind: Literal["build", "board"]
    root: str
    design: Design | None = None
    machine: Machine
    # The rules of the same maker for more copper layers, if it has any.
    more: Machine | None = None
    plan: dict[str, Any] | None = None
    note: str = ""
    findings: list[Finding] = []
    reasons: list[str] = []
    # The board edge that the user asked for, in words; empty if it is free.
    asked_edge: str = ""
    asked: Outline | None = None
    asked_layers: int | None = None
    seconds: float = Field(SECONDS, ge=5, le=600)
    jobs: int = Field(4, ge=1, le=4)
