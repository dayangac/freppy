from __future__ import annotations

from typing import TYPE_CHECKING

from ..base import Feature

if TYPE_CHECKING:
    import typer
    from fastapi import APIRouter

    from ...chat.actions import Action
    from ...engine import Engine


def _router(engine: Engine) -> APIRouter:
    from .router import router

    return router(engine)


def _commands(app: typer.Typer) -> None:
    from .command import commands

    commands(app)


def _actions() -> dict[str, Action]:
    from .actions import actions

    return actions()


feature = Feature(
    "mate",
    "Does it fit?",
    "Compares a connector of the board with the thing that plugs in: order, direction, voltage and place.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
