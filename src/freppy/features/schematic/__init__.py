from __future__ import annotations

from typing import TYPE_CHECKING

from ..base import Feature

if TYPE_CHECKING:
    import typer
    from fastapi import APIRouter

    from ...chat.actions import Action
    from ...engine import Engine


def _router(engine: Engine) -> APIRouter:
    from .router import make_router

    return make_router(engine)


def _commands(app: typer.Typer) -> None:
    from .command import add

    add(app)


def _actions() -> dict[str, Action]:
    from .actions import actions

    return actions()


feature = Feature(
    "schematic",
    "Schematic",
    "Draws a KiCad schematic for a board and shows the sheets of a design.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
