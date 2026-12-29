from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from ...author.schemas import Millimetres, Ref, SpecReply, Text
from ...models import Layers, Model, Outline, Usage

Basis = Literal["said", "datasheet", "assumed"]
Edge = Literal["any", "left", "right", "top", "bottom"]
Flow = Literal["in", "out", "inside"]
MAX_QUESTIONS = 3
MAX_TEXT = 600

Volts = Annotated[float, Field(ge=0, le=1000)]
Amps = Annotated[float, Field(ge=0, le=100)]


class SupplyReply(Model):
    name: Text = Field(description="Such as 12 V input, battery or 3.3 V output")
    at: list[Text] = Field(
        description="Refs of the connectors it enters or leaves by, or of the part that makes it"
    )
    flow: Flow = Field(description="in: feeds the board. out: feeds something outside. inside: else")
    volts: Volts | None = Field(description="Highest normal voltage; null if nobody can know it")
    amps: Amps | None = Field(
        description="Highest continuous current, for all loads together; null if nobody can know it"
    )
    quote: Text = Field(
        description="The exact words of the description with these numbers, or an empty string"
    )


class ConnectorReply(Model):
    ref: Ref
    carries: Text = Field(description="Its signals in pin order, such as 3.3 V, GND, SDA, SCL")
    edge: Edge = Field(description="any, unless the description names a side")


# The limits stand in the descriptions: a broken one would make the model answer twice.
class Ask(Model):
    question: Text
    proposal: Text = Field(description="The answer that your parts list already follows")
    others: list[Text] = Field(description="Other likely answers")
    changes: Text = Field(description="What on the board another answer would change")


class PlanReply(SpecReply):
    """The first author step, with what a person needs to judge it."""

    questions: list[Ask] = Field(description="At most 3")
    purpose: Text = Field(description="What the board is for, in one plain sentence")
    supplies: list[SupplyReply]
    connectors: list[ConnectorReply]
    not_covered: list[Text] = Field(
        description="At most 4: what a reader could expect of this board and will not get"
    )


class Figure(Model):
    """A number and what it rests on. `cite` holds the words or the page."""

    value: float | None = None
    basis: Basis = "assumed"
    cite: str = ""


class Supply(Model):
    id: str
    name: str
    at: list[str]
    flow: Flow
    volts: Figure
    amps: Figure


class PlannedPart(Model):
    ref: str
    role: str
    value: str
    basis: Basis = "assumed"
    # What is known about it before any money is spent on it.
    range: Figure | None = None
    range_text: str = ""
    missing: str = ""


class Connector(Model):
    ref: str
    role: str
    carries: str
    edge: Edge = "any"
    basis: Basis = "assumed"


class PlannedBoard(Model):
    """`outline` is an edge that was drawn or typed before the plan; it wins over the size."""

    width: Millimetres = 0
    height: Millimetres = 0
    size_is: Literal["exact", "at most"] = "exact"
    round: bool = False
    size_basis: Basis = "assumed"
    layers: Layers = 2
    layers_basis: Basis = "assumed"
    outline: Outline | None = None


class Question(Model):
    id: str
    about: str = "model"
    text: str
    proposal: str
    options: list[str] = Field(default_factory=list)
    changes: str
    answer: str = ""
    # What a yes to the proposal puts in place of a part that the library lacks.
    swap: dict[str, str] = Field(default_factory=dict)

    @property
    def settled(self) -> str:
        return self.answer or self.proposal


class Warning(Model):
    kind: str
    text: str


class Change(Model):
    """One line that the user changed."""

    line: str
    id: str = ""
    was: str
    now: str
    order: str = Field(description="The change as an instruction for the build")


class Estimate(Model):
    """`usual_usd` is None if the price of the model is not known."""

    builds: int
    model: str
    same_model: bool = True
    unpriced: bool = False
    usual_usd: float | None = None
    low_usd: float | None = None
    high_usd: float | None = None
    limit_usd: float
    over_usd: float
    calls: tuple[int, int]
    tokens: tuple[int, int]
    limit_calls: int | None = None
    limit_tokens: int | None = None
    seconds: tuple[int, int]


class BoardPlan(Model):
    id: str
    created: float
    status: Literal["open", "approved", "declined"] = "open"
    description: str
    machine: str
    model: str
    worker: str
    layouts: int = 1
    title: str
    purpose: str
    impossible: str = ""
    supplies: list[Supply] = Field(default_factory=list)
    parts: list[PlannedPart] = Field(default_factory=list)
    connectors: list[Connector] = Field(default_factory=list)
    board: PlannedBoard = PlannedBoard()
    assumptions: list[str] = Field(default_factory=list)
    not_covered: list[str] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    warnings: list[Warning] = Field(default_factory=list)
    estimate: Estimate
    changes: list[Change] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    usage: Usage = Usage()
    seconds: float = 0
    chat_id: str | None = None
    build_id: str | None = None
    # The answer of the model as it came, so that the build need not ask again.
    spec: dict[str, Any] = Field(default_factory=dict)
