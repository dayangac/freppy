from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from typing import Any

from ..models import Design


def copy_design(design: Design) -> Design:
    """A deep copy that shares the fills, which are only ever replaced whole."""
    fills = [z.filled for z in design.board.zones] if design.board else []
    return deepcopy(design, {id(f): f for f in fills})


def without_fills(design: Design) -> Design:
    if not design.board or not any(z.filled for z in design.board.zones):
        return design
    zones = [z.model_copy(update={"filled": {}}) for z in design.board.zones]
    board = design.board.model_copy(update={"zones": zones})
    return design.model_copy(update={"board": board})


def swap(output: Any, change: Callable[[dict], dict]) -> Any:
    """Apply `change` to every fill in a dumped design or repair result, without mutating it."""
    if not isinstance(output, dict):
        return output
    if isinstance(output.get("design"), dict):
        return {**output, "design": swap(output["design"], change)}
    board = output.get("board")
    if not isinstance(board, dict) or not board.get("zones"):
        return output
    zones = [{**z, "filled": change(z["filled"])} if z.get("filled") else z for z in board["zones"]]
    return {**output, "board": {**board, "zones": zones}}
