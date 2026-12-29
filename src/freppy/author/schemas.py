from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..models import Model

Ref = Annotated[str, Field(max_length=8, description="Reference such as U1, R2, C3, J1, D1")]
Text = Annotated[str, Field(max_length=600)]
Short = Annotated[str, Field(max_length=120)]
PinName = Annotated[str, Field(max_length=80, description="U1.PA0 or U1.6: part, dot, pin")]
Millimetres = Annotated[float, Field(ge=0, le=1000)]


class Dimension(Model):
    """A size of a part that the description or an assumption states."""

    kind: Literal["pitch", "hole", "body"] = Field(
        description="pitch: spacing between leads or pins. hole: drill diameter. body: outer size"
    )
    mm: float = Field(gt=0, le=1000)


class PartNeed(Model):
    ref: Ref
    role: Short
    value: Short = Field(description="Value or part number to print, such as 10k or ATtiny412")
    symbol_queries: list[Short] = Field(
        min_length=1, max_length=3, description="Symbol search words, most specific first"
    )
    footprint_queries: list[Short] = Field(max_length=2, description="Footprint search words")
    dimensions: list[Dimension] = Field(
        default_factory=list, max_length=4,
        description="Sizes the description or your assumptions state for this part, if any",
    )  # fmt: skip


class BlockParam(Model):
    name: Short
    value: float


class BlockUse(Model):
    """A ready block from the list, put on the board as B1, B2 and so on."""

    ref: str = Field(pattern=r"^B[1-9]\d?$", description="B1, B2 and so on")
    block: Short = Field(description="Name from the list of blocks")
    params: list[BlockParam] = Field(default_factory=list, max_length=8)


class SpecReply(Model):
    title: Short
    requirements: list[Text] = Field(min_length=1, max_length=30)
    assumptions: list[Text] = Field(max_length=20)
    questions: list[Text] = Field(max_length=10)
    impossible: Text = Field(description="Why no board can satisfy this, or an empty string")
    width: Millimetres = Field(description="0 when the description gives no size")
    height: Millimetres
    size_is: Literal["exact", "at most"] = Field(
        "exact", description="at most: the size is an upper limit, so a smaller board is fine"
    )
    placement: list[Text] = Field(
        max_length=15,
        description="Where the description itself says something must sit; empty if it does not",
    )
    functional: list[Text] = Field(
        default_factory=list, max_length=8,
        description="Placement the function needs although the description does not say it",
    )  # fmt: skip
    pours: Literal["wanted", "not wanted", "unstated"] = Field(
        "unstated", description="What the description says about copper pours or ground planes"
    )
    round: bool = Field(
        False, description="The description asks for a round board; width is its diameter"
    )
    layers: Literal[0, 1, 2, 4] = Field(
        0, description="Copper layers the description asks for, 0 if it does not say"
    )
    parts: list[PartNeed] = Field(max_length=60)


class SpecWithBlocks(SpecReply):
    blocks: list[BlockUse] = Field(max_length=12, description="Blocks from the list to use")


class Supply(Model):
    """A supply as the user approved it. Its net must carry at least these amps."""

    name: Text = ""
    refs: list[Ref] = Field(max_length=60)
    volts: float | None = Field(None, ge=-1000, le=1000)
    amps: float = Field(ge=0, le=1000)


class Approved(Model):
    """The first step as the user approved it, so that no model is asked for it again."""

    spec: SpecReply
    supplies: list[Supply] = Field(default_factory=list, max_length=60)


class ApprovedWithBlocks(Approved):
    spec: SpecWithBlocks


class Pick(Model):
    ref: Ref
    symbol: int = Field(description="Number of the chosen symbol, or -1 if none fits")
    footprint: int = Field(description="Number of the chosen footprint, or -1 if none fits")
    reason: Short
    symbol_queries: list[Short] = Field(max_length=3, description="New search when symbol is -1")
    footprint_queries: list[Short] = Field(max_length=2)
    value: Short = Field(
        "", description="Name of the part taken instead of one marked (assumed), otherwise empty"
    )


class PickReply(Model):
    picks: list[Pick] = Field(max_length=60)


class NetReply(Model):
    name: Short
    pins: list[PinName] = Field(max_length=200)


class ValueReply(Model):
    ref: Ref
    value: Short


class RailCurrent(Model):
    net: Short
    amps: float = Field(ge=0, le=100, description="Highest continuous load current on this net")
    volts: float = Field(0, ge=0, le=1000, description="Highest normal voltage of this net")
    basis: Short = Field(description="Where the number comes from")


class NetlistReply(Model):
    nets: list[NetReply] = Field(max_length=200)
    no_connect: list[PinName] = Field(
        max_length=300, description="Every pin left open on purpose"
    )
    values: list[ValueReply] = Field(max_length=60, description="Values to change")
    currents: list[RailCurrent] = Field(
        default_factory=list, max_length=20, description="One entry per supply net and per net with 0.5 A or more"
    )
    add_parts: list[PartNeed] = Field(max_length=20, description="Parts the circuit still needs")
    remove_parts: list[Ref] = Field(max_length=20)
    notes: list[Text] = Field(max_length=20)


class NetlistWithBlocks(NetlistReply):
    blocks: list[BlockUse] = Field(
        max_length=12,
        description="Only to add a block, or to replace the block of the same ref; usually empty",
    )


class Rule(Model):
    """A relative placement wish."""

    kind: Literal["near", "edge", "row", "column", "group", "apart", "corner", "bottom", "fixed"]
    items: list[PinName] = Field(
        min_length=1,
        max_length=20,
        description="Parts such as U1; `near` takes two and also allows pins such as U1.VCC",
    )
    edge: Literal[
        "", "left", "right", "top", "bottom",
        "top-left", "top-right", "bottom-left", "bottom-right",
    ] = Field("", description="edge: one side. corner: two sides, such as top-left")  # fmt: skip
    distance: Millimetres = Field(
        0, description="near, group, apart: free space between the parts in mm"
    )
    x: Millimetres = 0
    y: Millimetres = 0
    must: bool = Field(False, description="True if later tuning must not loosen it")


class Idea(Model):
    name: Short
    rationale: Text
    rules: list[Rule] = Field(max_length=80)
    width: Millimetres = Field(0, description="Board width; ignored when the size is given")
    height: Millimetres = 0


class Demand(Model):
    number: int = Field(description="Number of the placement demand")
    rules: list[Rule] = Field(max_length=20, description="Rules that together ensure it")
    unmet: Text = Field(description="Why no rule can ensure it, or an empty string")


class LayoutReply(Model):
    demands: list[Demand] = Field(max_length=15, description="One entry per placement demand")
    ideas: list[Idea] = Field(min_length=1, max_length=6)


class Objection(Model):
    severity: Literal["error", "warning"]
    claim: Text
    requirement: Text = Field(description="The words of the description or the rule it breaks")
    pins: list[PinName] = Field(max_length=20)
    nets: list[Short] = Field(max_length=20)


class PinRange(Model):
    """The voltages the circuit can put on a pin, beside what its datasheet allows."""

    pin: PinName
    low: float = Field(description="Lowest voltage the circuit can put on it, in V")
    high: float = Field(description="Highest voltage the circuit can put on it, in V")
    when: Text = Field(description="What makes it lowest and highest")
    allowed_low: float | None = Field(description="Null if the facts give none")
    allowed_high: float | None = Field(description="At this board's supply; null if none")
    kind: Literal["operating", "absolute"]
    fact: Text = Field(description="The entry of datasheet_facts that sets the range")


class RefuteReply(Model):
    ranges: list[PinRange] = Field(
        default_factory=list, max_length=60,
        description="One entry per chip pin that has a voltage range in datasheet_facts",
    )  # fmt: skip
    objections: list[Objection] = Field(max_length=20)
