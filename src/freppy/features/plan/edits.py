from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from ...author.schemas import Millimetres, Ref, SpecReply
from ...engine import Conflict
from ...engine.builds import MAX_SPEC
from ...models import BuildConfig, Layers, Model
from .model import MAX_TEXT, Amps, BoardPlan, Change, Edge, Figure, Supply, Volts
from .planner import judge

Line = Annotated[str, Field(max_length=MAX_TEXT)]
Name = Annotated[str, Field(max_length=120)]
MAX_NOTES = 10


class PurposeEdit(Model):
    line: Literal["purpose"]
    text: Line = Field(min_length=3)


class SupplyEdit(Model):
    line: Literal["supply"]
    id: Name
    volts: Volts | None = None
    amps: Amps | None = None


class PartEdit(Model):
    """An empty value takes the part off the board."""

    line: Literal["part"]
    id: Ref
    value: Name


class ConnectorEdit(Model):
    line: Literal["connector"]
    id: Ref
    edge: Edge


class BoardEdit(Model):
    """0 for both sides leaves the size to the layout."""

    line: Literal["board"]
    width: Millimetres | None = None
    height: Millimetres | None = None
    size_is: Literal["exact", "at most"] | None = None
    layers: Layers | None = None


class AssumptionEdit(Model):
    line: Literal["assumption"]
    index: int = Field(ge=0)
    text: Line


class AnswerEdit(Model):
    line: Literal["question"]
    id: Name
    answer: Line


class NoteEdit(Model):
    """With an index an addition is changed, or taken back if the text is empty."""

    line: Literal["note"]
    index: int | None = Field(None, ge=0)
    text: Line


class LimitEdit(Model):
    line: Literal["limit"]
    usd: float = Field(gt=0, le=1000)


Edit = Annotated[
    PurposeEdit | SupplyEdit | PartEdit | ConnectorEdit | BoardEdit | AssumptionEdit | AnswerEdit
    | NoteEdit | LimitEdit,
    Field(discriminator="line"),
]  # fmt: skip
EDITS = TypeAdapter(list[Edit])


def clean(text: str) -> str:
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", text).split())


def edit(plan: BoardPlan, edits: list[Any]) -> BoardPlan:
    """The plan with the user's changes, which win over what the model chose."""
    if plan.status != "open":
        raise Conflict("this plan is no longer open; ask for a new one")
    plan = plan.model_copy(deep=True)
    for item in edits:
        _APPLY[type(item)](plan, item)
    return judge(plan)


def _one(items: list[Any], name: str, key: str = "ref") -> Any:
    for item in items:
        if getattr(item, key) == name:
            return item
    raise ValueError(f"the plan has no line {name!r}")


def _note(plan: BoardPlan, line: str, id_: str, was: str, now: str, order: str) -> None:
    """Remember a change once per line, so that going back leaves no trace."""
    old = next((c for c in plan.changes if (c.line, c.id) == (line, id_)), None)
    first = old.was if old else was
    plan.changes = [c for c in plan.changes if c is not old]
    if first != now:
        plan.changes.append(Change(line=line, id=id_, was=first, now=now, order=order))


def _purpose(plan: BoardPlan, e: PurposeEdit) -> None:
    text = clean(e.text)
    _note(plan, "purpose", "", plan.purpose, text, f"Purpose of the board: {text}")
    plan.purpose = text


def _amount(value: float | None, unit: str) -> str:
    return "unknown" if value is None else f"{value:g} {unit}"


def supply_text(s: Supply) -> str:
    return f"{_amount(s.volts.value, 'V')}, {_amount(s.amps.value, 'A')}"


def _supply(plan: BoardPlan, e: SupplyEdit) -> None:
    s = _one(plan.supplies, e.id, "id")
    was = supply_text(s)
    for name in ("volts", "amps"):
        value = getattr(e, name)
        if value is not None and value != getattr(s, name).value:
            setattr(s, name, Figure(value=value, basis="said", cite="Changed by you"))
    if e.amps is not None:
        for q in plan.questions:
            if q.about == f"current:{s.id}":
                q.answer = f"{e.amps:g} A"
    _supply_note(plan, s, was)


def _supply_note(plan: BoardPlan, s: Supply, was: str) -> None:
    place = f" at {', '.join(s.at)}" if s.at else ""
    _note(plan, "supply", s.id, was, supply_text(s),
          f"{s.name}{place}: {supply_text(s)} at most, all loads together. Copper and parts must carry it.")  # fmt: skip


def _part(plan: BoardPlan, e: PartEdit) -> None:
    p, value = _one(plan.parts, e.id), clean(e.value)
    order = f"{p.ref} ({p.role}) is {value}." if value else f"Leave out {p.ref} ({p.role})."
    _note(plan, "part", p.ref, p.value, value, order)
    p.value, p.basis, p.missing, p.range, p.range_text = value, "said", "", None, ""


def _connector(plan: BoardPlan, e: ConnectorEdit) -> None:
    c = _one(plan.connectors, e.id)
    where = "at any edge" if e.edge == "any" else f"at the {e.edge} edge"
    _note(plan, "connector", c.ref, c.edge, e.edge, f"{c.ref} ({c.role or c.carries}) sits {where}.")
    c.edge, c.basis = e.edge, "said"


def size_text(plan: BoardPlan) -> str:
    b = plan.board
    if b.outline and b.outline.shape != "fit":
        o = b.outline
        return f"{o.width:g} x {o.height:g} mm" if o.shape == "rect" else f"as drawn ({o.shape})"
    if not b.width:
        return "as small as the parts allow"
    size = f"{b.width:g} mm across" if b.round else f"{b.width:g} x {b.height:g} mm"
    return f"at most {size}" if b.size_is == "at most" else size


def _board(plan: BoardPlan, e: BoardEdit) -> None:
    b, was = plan.board, size_text(plan)
    if {"width", "height", "size_is"} & e.model_fields_set:
        width = b.width if e.width is None else e.width
        height = b.height if e.height is None else e.height
        if bool(width) != bool(height):
            raise ValueError("give width and height, or 0 for both")
        b.width, b.height, b.size_is = width, height, e.size_is or b.size_is
        b.round = b.round and width == height
        b.outline, b.size_basis = None, "said"
        _note(plan, "size", "", was, size_text(plan), f"Board size: {size_text(plan)}.")
    if e.layers and e.layers != b.layers:
        _note(plan, "layers", "", str(b.layers), str(e.layers), f"Copper layers: {e.layers}.")
        b.layers, b.layers_basis = e.layers, "said"


def _assumption(plan: BoardPlan, e: AssumptionEdit) -> None:
    if e.index >= len(plan.assumptions):
        raise ValueError(f"the plan has no assumption {e.index + 1}")
    was, now = plan.assumptions[e.index], clean(e.text)
    order = f'"{now}" instead of "{was}"' if now else f'Do not assume: "{was}"'
    _note(plan, "assumption", str(e.index), was, now, order)
    # The place stays, because later changes name it by its number.
    plan.assumptions[e.index] = now


def _answer(plan: BoardPlan, e: AnswerEdit) -> None:
    q = _one(plan.questions, e.id, "id")
    q.answer = clean(e.answer)
    if q.about.startswith("current:"):
        s = _one(plan.supplies, q.about.partition(":")[2], "id")
        if q.answer:
            _supply(plan, SupplyEdit(line="supply", id=s.id, amps=read_amps(q.answer)))
        else:
            _as_proposed(plan, s, read_amps(q.proposal))


def read_amps(text: str) -> float:
    """One plain current. Two numbers, a range or 1,500 can be read in more than one way."""
    found = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(m?)A?", text.strip(), re.IGNORECASE)
    if not found or re.fullmatch(r"0*[1-9]\d*[.,]\d{3}", found[1]):
        raise ValueError("give the current as a number, such as 2 A")
    return float(found[1].replace(",", ".")) / (1000 if found[2] else 1)


def _as_proposed(plan: BoardPlan, s: Supply, amps: float) -> None:
    """Back to the proposal, which is not the user's number."""
    s.amps = Figure(value=amps)
    old = next((c for c in plan.changes if (c.line, c.id) == ("supply", s.id)), None)
    if old:
        plan.changes.remove(old)
        if s.volts.cite == "Changed by you":
            _supply_note(plan, s, old.was)


def proposed(plan: BoardPlan) -> dict[str, float]:
    """Currents that stand as the plan proposed them, by supply."""
    return {
        q.about.partition(":")[2]: read_amps(q.proposal)
        for q in plan.questions if q.about.startswith("current:") and not q.answer
    }  # fmt: skip


def needed_amps(plan: BoardPlan, s: Supply) -> float | None:
    """What the copper must carry; a proposal that nobody changed counts."""
    return s.amps.value or proposed(plan).get(s.id)


def _add_note(plan: BoardPlan, e: NoteEdit) -> None:
    text = clean(e.text)
    if len(text) < 3 and (text or e.index is None):
        raise ValueError("write a few words")
    if e.index is not None:
        if e.index >= len(plan.notes):
            raise ValueError(f"the plan has no addition {e.index + 1}")
        plan.notes[e.index : e.index + 1] = [text] if text else []
        return
    if len(plan.notes) >= MAX_NOTES:
        raise ValueError(f"at most {MAX_NOTES} additions fit in a plan")
    plan.notes.append(text)


def _limit(plan: BoardPlan, e: LimitEdit) -> None:
    plan.estimate.limit_usd = round(e.usd, 2)


_APPLY = {
    PurposeEdit: _purpose, SupplyEdit: _supply, PartEdit: _part, ConnectorEdit: _connector,
    BoardEdit: _board, AssumptionEdit: _assumption, AnswerEdit: _answer, NoteEdit: _add_note,
    LimitEdit: _limit,
}  # fmt: skip


def orders(plan: BoardPlan) -> list[str]:
    """What the user decided, as instructions for the build."""
    answered = [
        f"{q.text} {q.settled.rstrip('.')}"
        + (" (proposed, not the user's number)." if q.about.startswith("current:") and not q.answer else ".")
        for q in plan.questions
    ]  # fmt: skip
    return [*answered, *(c.order for c in plan.changes), *plan.notes]


def build_text(plan: BoardPlan) -> str:
    """The description with the decisions, for every later step that reads it."""
    found = orders(plan)
    if not found:
        return plan.description
    lines = [f"{n}. {text}" for n, text in enumerate(found, 1)]
    return (
        f"{plan.description}\n\nDecided with the user before the build. Where this differs from the "
        "text above, this wins:\n" + "\n".join(lines)
    )


def approved(plan: BoardPlan) -> dict[str, Any]:
    """What the build takes over instead of asking the model for its first step again."""
    try:
        spec = SpecReply.model_validate(plan.spec | {"questions": []})
    except ValidationError as exc:
        raise ValueError(f"the plan is not complete: {exc.errors()[0]['msg']}") from None
    if plan.impossible:
        raise ValueError(f"this board cannot be built as described: {plan.impossible}")
    b, now = plan.board, {p.ref: p for p in plan.parts}
    swaps = {
        q.about.partition(":")[2]: q.swap for q in plan.questions if q.swap and not q.answer
    }
    if lost := [need.ref for need in spec.parts if need.ref not in now]:
        raise ValueError(f"the plan has no line for {', '.join(lost)}")
    if (size := len(build_text(plan))) > MAX_SPEC:
        raise ValueError(
            f"description, answers and additions have {size:,} characters, a build takes "
            f"{MAX_SPEC:,}; shorten them"
        )
    parts, guessed = [], proposed(plan)
    for need in spec.parts:
        value = now[need.ref].value
        if not value:
            continue
        if swap := swaps.get(need.ref) if value == need.value else None:
            need = need.model_copy(update={
                "value": swap["value"], "symbol_queries": [swap["symbol"]],
                "footprint_queries": [swap["footprint"]], "dimensions": [],
            })  # fmt: skip
        elif value != need.value:
            # The old footprint words would pull the old part back in.
            need = need.model_copy(update={
                "value": value, "symbol_queries": [value, *need.symbol_queries][:3],
                "footprint_queries": _packages(need, value),
            })  # fmt: skip
        parts.append(need)
    if not parts:
        raise ValueError("the plan has no parts left")
    placed = {c.id for c in plan.changes if c.line == "connector"}
    sides = [
        f"{c.ref} sits at the {c.edge} edge" for c in plan.connectors
        if c.ref in placed and c.edge != "any"
    ]  # fmt: skip
    spec = spec.model_copy(update={
        "parts": parts, "assumptions": [a for a in plan.assumptions if a],
        "requirements": [*spec.requirements, *orders(plan)], "placement": [*spec.placement, *sides],
        "width": b.width, "height": b.height, "size_is": b.size_is, "round": b.round,
        "layers": b.layers,
    })  # fmt: skip
    supplies = [
        {"name": s.name + " (proposed current)" * (s.id in guessed), "refs": refs,
         "volts": s.volts.value, "amps": amps}
        for s in plan.supplies
        if (amps := needed_amps(plan, s)) and (refs := [r for r in s.at if r in now and now[r].value])
    ]  # fmt: skip
    return {"spec": spec.model_dump(mode="json"), "supplies": supplies}


def blocked(plan: BoardPlan) -> str:
    """Why this plan cannot be built as it stands, or nothing."""
    try:
        approved(plan)
    except ValueError as exc:
        return str(exc)
    return ""


def _packages(need: Any, value: str) -> list[str]:
    plain = need.ref.rstrip("0123456789") in ("R", "C", "L", "FB", "D", "J")
    return need.footprint_queries if plain else [value]


def build_config(plan: BoardPlan, base: BuildConfig) -> BuildConfig:
    """`base` holds the models and what may still be spent."""
    b = plan.board
    return base.model_copy(update={
        "machine": plan.machine, "outline": b.outline, "layers": b.layers,
        "candidates": plan.layouts,
        "max_cost_usd": min(base.max_cost_usd, plan.estimate.limit_usd),
    })  # fmt: skip
