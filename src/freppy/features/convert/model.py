from __future__ import annotations

import keyword
import re
from typing import Literal

from pydantic import Field, model_validator

from ...models import Model, PartShape
from .errors import ConvertError

MAX_PADS = 3000
MAX_POINTS = 200_000
LIMIT = 1000.0
# Words of JavaScript, and what a written pcb.py file calls itself.
_WORDS = (
    "arguments await case catch const debugger default delete do enum eval export extends false "
    "function implements interface let new null package private protected public static super "
    "switch this throw true typeof undefined var void footprint "
    "part point cube cylinder add convex"
)
TAKEN = frozenset(_WORDS.split()).union(keyword.kwlist)


class Mark(Model):
    """A drawn line in the part's own frame, y down."""

    layer: Literal["silk", "fab"] = "silk"
    points: list[tuple[float, float]] = Field(min_length=2)
    width: float = Field(0.12, ge=0, le=10)
    closed: bool = False


class Component(Model):
    """A part with what a `PartShape` has no place for."""

    shape: PartShape
    marks: list[Mark] = Field(default_factory=list)
    description: str = ""
    origin: str = ""
    lost: list[str] = Field(default_factory=list)
    unproven: str = ""
    openings: bool = Field(True, description="whether the source says where mask and paste go")

    @model_validator(mode="after")
    def _sane(self) -> Component:
        pads = self.shape.pads
        if len(pads) > MAX_PADS:
            raise ValueError(f"more than {MAX_PADS} pads")
        points = sum(len(loop) for p in pads for loop in p.polygons)
        points += sum(len(m.points) for m in self.marks)
        if points > MAX_POINTS:
            raise ValueError("the outlines have too many points")
        for p in pads:
            values = [p.x, p.y, p.width, p.height, p.rotation, p.corner, p.drill or 0,
                      p.drill_height or 0, *p.drill_offset]  # fmt: skip
            values += [v for loop in p.polygons for q in loop for v in q]
            if not all(-LIMIT <= v <= LIMIT for v in values) or min(p.width, p.height) <= 0:
                raise ValueError(f"pad {p.number[:20]} has an impossible size or position")
            if (p.drill is not None and p.drill <= 0) or (p.drill_height or 1) <= 0:
                raise ValueError(f"pad {p.number[:20]} has a hole without a size")
        loose = [q for m in self.marks for q in m.points] + self.shape.courtyard
        if not all(-LIMIT <= v <= LIMIT for q in loose for v in q):
            raise ValueError("a drawing lies outside the part")
        return self

    @property
    def name(self) -> str:
        return self.shape.name


class Output(Model):
    """One written file. `left_out` says what the format has no place for."""

    format: str
    filename: str
    text: str
    left_out: list[str] = Field(default_factory=list)


def identifier(name: str) -> str:
    """The name as a word that Python and JavaScript both accept."""
    word = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "part"
    return f"part_{word}" if word[0].isdigit() or word in TAKEN else word


def filename(name: str) -> str:
    return re.sub(r"[^\w.,+()-]+", "_", name).strip("._")[:100] or "part"


def plain(text: str, limit: int = 200) -> str:
    """One line of harmless text for a comment."""
    text = re.sub(r"[^\x20-\x7e\u00a0-\uffff]+", " ", text)
    return " ".join(text.replace("*/", "* /").split())[:limit]


def need_copper(part: Component) -> None:
    if not part.shape.pads:
        raise ConvertError(f"{part.name} has no pads")
