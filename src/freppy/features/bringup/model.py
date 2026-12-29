from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from ...models import Cite

Known = Literal["circuit", "datasheet", "unknown"]
Group = Literal["look", "resistance", "power", "supplies", "control", "program", "signals"]
Direction = Literal["input", "output", "both", "unknown"]

GROUPS: dict[str, str] = {
    "look": "Look before power",
    "resistance": "Resistance, power off",
    "power": "Power on",
    "supplies": "Supplies",
    "control": "Reset, boot and clock",
    "program": "Programming",
    "signals": "Buses and outputs",
}
KNOWN: dict[str, str] = {
    "circuit": "from the circuit",
    "datasheet": "from the datasheet",
    "unknown": "not known",
}


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Place(Item):
    """A pad to look at or touch. Without a board there is no position."""

    ref: str
    pin: str = ""
    name: str = ""
    net: str | None = None
    x: float | None = None
    y: float | None = None
    side: Literal["top", "bottom", "both"] | None = None
    note: str = ""


class Expect(Item):
    """What a meter should show. `low` and `high` are only set when something states them."""

    unit: Literal["V", "Ω", "MHz"]
    value: float | None = None
    low: float | None = None
    high: float | None = None
    value_from: str = ""
    range_from: str = ""


class Look(Item):
    """What to look at when a reading is wrong. `when` is the direction of the error."""

    when: Literal["low", "high"]
    text: str
    refs: list[str] = []
    nets: list[str] = []


class Step(Item):
    id: str
    group: Group
    title: str
    do: str
    known: Known
    why: str = ""
    cites: list[Cite] = []
    places: list[Place] = []
    more_places: int = 0
    black: Place | None = None
    expect: Expect | None = None
    look: list[Look] = []
    danger: bool = False


class Hazard(Item):
    kind: Literal["mains", "voltage", "lithium", "hot", "grounds"]
    title: str
    text: str
    refs: list[str] = []
    nets: list[str] = []


class PinRow(Item):
    """One pin of a controller. `reserved` says why it should be left alone, and who says so."""

    number: str
    name: str
    net: str | None = None
    label: str = ""
    code: str | None = None
    # Other ports of the chip that are joined to the same package pin.
    also: list[str] = []
    direction: Direction = "unknown"
    direction_from: str = ""
    on: list[str] = []
    reserved: str = ""
    reserved_from: str = ""
    cite: Cite | None = None


class LeftOut(Item):
    """A wired pin that gets no name in the files for the firmware."""

    number: str
    name: str
    net: str
    why: str


class Controller(Item):
    """`family` decides how firmware names a pin. `marks` says where the marked pins come from."""

    ref: str
    value: str
    family: str
    rows: list[PinRow]
    left: list[LeftOut] = []
    marks: str = ""


class Sheet(Item):
    name: str
    digest: str
    hazards: list[Hazard] = []
    steps: list[Step] = []
    controllers: list[Controller] = []
    missing: list[str] = []


class Entry(Item):
    done: bool = False
    value: float | None = None


class Verdict(Item):
    """`far`: no tolerance is known, but the reading is far from the expected value."""

    state: Literal["ok", "outside", "far", "noted"]
    text: str
    look: list[Look] = []
