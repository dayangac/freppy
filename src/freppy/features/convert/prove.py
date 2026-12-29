from __future__ import annotations

from .compare import Proof, compare, not_proven
from .errors import ConvertError
from .formats import format_of
from .lands import Land, lands_of
from .model import Component, Output


def wanted(part: Component, openings: bool) -> list[Land]:
    lands = lands_of(part.shape)
    return [x for x in lands if x.sides or x.hole or openings]


def prove(part: Component, output: Output) -> Proof:
    """Read a written file back with something that is not its writer."""
    found = format_of(output.format)
    openings = found.openings and part.openings
    try:
        got = found.read(output.text)
    except ConvertError as e:
        return not_proven(str(e))
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return not_proven(f"the file could not be read back: {type(e).__name__}")
    return compare(wanted(part, openings), got, found.judge, openings=openings)
