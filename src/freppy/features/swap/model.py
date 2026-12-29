from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

State = Literal["yes", "no", "unknown"]
MOST_TEXT = 1000


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ask(Item):
    """What a person has instead of the part `ref`."""

    ref: str = Field(min_length=1, max_length=80)
    # A symbol or a footprint of the libraries, or `project:Name`.
    part: str | None = Field(None, max_length=250)
    value: str | None = Field(None, max_length=200)
    footprint: str | None = Field(None, max_length=250)
    pins: str | None = Field(None, max_length=MOST_TEXT)
    # What the data sheets say about the new part and about the old one.
    facts: str | None = Field(None, max_length=MOST_TEXT)
    old_facts: str | None = Field(None, max_length=MOST_TEXT)


class Reason(Item):
    """`bad` settles that it does not fit; `open` cannot be known; `note` changes nothing."""

    state: Literal["bad", "open", "good", "note"]
    text: str
    pin: str = ""
    net: str | None = None
    refs: list[str] = []
    # What to type so that the question is settled.
    ask: str = ""
    # Whether that is about the part on the board.
    ask_old: bool = False


class Pair(Item):
    """One pin of the new part, and the pin of the old one that does the same job."""

    number: str
    name: str = ""
    old: str = ""
    old_name: str = ""
    net: str | None = None
    state: State
    why: str = ""


class Result(Item):
    ref: str
    old: str
    new: str
    old_footprint: str = ""
    new_footprint: str = ""
    state: State
    headline: str
    pairs: list[Pair] = []
    reasons: list[Reason] = []
    # Whether the tracks can stay as they are; None without a board.
    same_pads: bool | None = None
    # Whether every pin has a place, so that a version can be made.
    can_make: bool = False
    not_compared: str = ""


class Made(Item):
    result: Result
    build_id: str | None = None
    path: str | None = None
    # What KiCad's DRC finds on the copy that the original did not have.
    kicad_new: list[str] = []
    finished: bool | None = None
    tracks: Literal["kept", "laid again"]
    notes: list[str] = []


class Row(Item):
    ref: str
    value: str
    footprint: str = ""
    pins: int
    kind: str


class Hit(Item):
    source: str
    about: str = ""
    footprint: str = ""
    kind: Literal["symbol", "footprint", "project"]
