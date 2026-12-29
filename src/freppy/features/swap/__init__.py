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
    "swap",
    "Swap a part",
    "Compares a part of the board with the one you have, pin by pin, and makes a new version with it.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
