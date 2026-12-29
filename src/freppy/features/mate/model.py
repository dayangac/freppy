from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

State = Literal["yes", "no", "unknown"]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Thing(Item):
    """One pin of what plugs in, seen from that thing: `way` "out" means that it drives the pin."""

    number: str
    name: str
    # GND, VCC, NC, GPIO, or a signal such as SDA, TX and MOSI.
    role: str
    # Other functions that the same pin offers.
    also: list[str] = []
    way: Literal["in", "out", "both"] = "both"
    # A supply is given at `gives` volts, or taken between `low` and `high`.
    gives: float | None = None
    low: float | None = None
    high: float | None = None
    # It may be tied straight to a supply or to ground.
    strap: bool = False
    # The thing does not work without it.
    needed: bool = False


class Variant(Item):
    """One pin order. `level` is the voltage of its signals, `bears` the highest that they accept."""

    id: str
    title: str
    pins: list[Thing] = Field(min_length=1, max_length=80)
    level: float | None = None
    bears: float | None = None
    source: str = ""
    read_on: str = ""
    # Makers of such modules use different orders, so the print on the module decides.
    compare: bool = False
    remark: str = ""


class Entry(Item):
    """`cable` joins number to number in a plug with one way in; `stack` sits on the board by position."""

    id: str
    title: str
    group: str
    join: Literal["cable", "stack"]
    rows: Literal[1, 2] = 1
    pitch: float | None = None
    # What the footprint of a connector that has to be of one kind is called.
    plug: str = ""
    plug_name: str = ""
    host: bool = False
    variants: list[Variant]


class Reason(Item):
    """`bad` settles that it does not fit; `open` cannot be known; `note` changes nothing."""

    state: Literal["bad", "open", "good", "note"]
    text: str
    pin: str = ""
    theirs: str = ""
    net: str | None = None
    refs: list[str] = []


class Pair(Item):
    """One pin of what plugs in and the pin of the board that it meets."""

    number: str
    name: str
    pin: str
    net: str | None = None
    state: State
    # What shows that this pin is right.
    why: str = ""


class Tried(Item):
    variant: str
    title: str
    state: State
    headline: str
    # How it has to sit, if that is not the plain way: turned, or on the other side of the board.
    only: str = ""
    pairs: list[Pair] = []
    reasons: list[Reason]
    source: str = ""
    read_on: str = ""
    compare: bool = False
    remark: str = ""
    # Said under an answer without a fault.
    not_compared: str = ""


class Fit(Item):
    ref: str
    entry: str
    title: str
    state: State
    headline: str
    # Set when the answer depends on which variant the person has.
    ask: bool = False
    tried: list[Tried]


class Plug(Item):
    """A connector of the board that something can be plugged into."""

    ref: str
    value: str
    pins: int
    nets: list[str]
    likely: list[str] = []


class Kind(Item):
    """A variant as the page lists it."""

    id: str
    title: str
    order: list[str]
    source: str
    read_on: str
    compare: bool
    remark: str


class Choice(Item):
    id: str
    title: str
    group: str
    sides: bool
    variants: list[Kind]


class Overview(Item):
    has_board: bool
    plugs: list[Plug]
    things: list[Choice]
