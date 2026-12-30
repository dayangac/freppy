from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

State = Literal["yes", "no", "unknown"]
Way = Literal["input", "output", "both", "unknown"]
Kind = Literal["arduino", "idf", "pico", "python", "circuitpython", "cubemx", "hal", "zephyr"]
# number: a plain integer. gpio: surely a GPIO number. chip: surely a port of the chip.
# analog: a small number given to analogRead, a channel on some cores and a pin on others.
# port: PA5 as an Arduino sketch writes it. name: A0, D5 or SDA, which the core or the board defines.
Numbering = Literal["number", "analog", "gpio", "chip", "port", "name"]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Spot(Item):
    file: str
    line: int
    # What the code does there, such as pinMode.
    what: str = ""


class CodePin(Item):
    """One pin as the code names it. `line` is where the name gets its value."""

    name: str = ""
    raw: str
    numbering: Numbering
    direction: Way = "unknown"
    role: str = ""
    # Words beside the name that say what hangs there, such as DHT or SERVO.
    about: str = ""
    file: str
    line: int
    uses: list[Spot] = []


class NotRead(Item):
    text: str
    why: str
    file: str
    line: int


class Program(Item):
    """What was read out of one firmware project."""

    path: str
    kind: Kind | None = None
    # Chip and board, if the project states them.
    chip: str = ""
    board: str = ""
    pins: list[CodePin] = []
    not_read: list[NotRead] = []
    notes: list[str] = []
    # Where Serial is started without pins of its own.
    serial: str = ""
    files: int = 0
    # Several programs in one folder: which ones, so that a person can pick.
    programs: list[str] = []


class Reason(Item):
    """`bad` settles that it does not match; `open` cannot be known; `note` changes nothing."""

    state: Literal["bad", "open", "good", "note"]
    text: str
    pin: str = ""
    net: str | None = None
    refs: list[str] = []
    file: str = ""
    line: int = 0


class Row(Item):
    """One pin of the code and what the board has there."""

    name: str = ""
    raw: str
    code: str = ""
    # Package pin of the chip.
    number: str = ""
    net: str | None = None
    on: list[str] = []
    direction: Way = "unknown"
    role: str = ""
    file: str
    line: int
    state: State
    why: str = ""


class Chip(Item):
    ref: str
    value: str


class Result(Item):
    path: str
    ref: str = ""
    chip: str = ""
    state: State
    headline: str
    # How a number in the code became a pin of the chip.
    table: str = ""
    rows: list[Row] = []
    reasons: list[Reason] = []
    not_read: list[NotRead] = []
    unused: list[str] = []
    chips: list[Chip] = []
    programs: list[str] = []
    not_compared: str = ""


class Ask(Item):
    path: str = Field(min_length=1, max_length=500)
    # Which controller, if the board has several.
    ref: str | None = Field(None, max_length=80)
    # The board or core that the code is built for, such as esp32dev.
    board: str | None = Field(None, max_length=80)


class Found(Item):
    path: str
    kind: str
