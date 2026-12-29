from __future__ import annotations

from ..frep import BoardField, Union, from_design
from ..models import Board, Design, Part, PartShape
from .errors import PartError


def to_board_field(shape: PartShape) -> BoardField:
    """The part alone on a two-layer board, with its drills as separate fields."""
    ref = shape.name
    pads = [p.model_copy(update={"ref": ref}) for p in shape.pads]
    return from_design(
        Design(
            name=ref,
            format="kicad",
            source=shape.source,
            parts=[Part(ref=ref, mpn=shape.mpn)],
            board=Board(layers=["F.Cu", "B.Cu"], pads=pads),
        )
    )


def to_field(shape: PartShape, layer: str | None = None) -> Union:
    """Copper as one distance field. Each leaf's tag holds the pad number, layer and part name."""
    board = to_board_field(shape)
    if board.skipped:
        raise PartError(f"{shape.name}: {board.skipped[0]}")
    nodes = [n for n in map(board.layer, [layer] if layer else board.layers) if n]
    if not nodes:
        raise PartError(f"{shape.name} has no copper{f' on {layer}' if layer else ''}")
    return nodes[0] if len(nodes) == 1 else Union(tuple(nodes))
