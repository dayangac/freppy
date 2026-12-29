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
    "watch",
    "Watch",
    "Runs the free checks again each time a design is saved, on a copy.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
