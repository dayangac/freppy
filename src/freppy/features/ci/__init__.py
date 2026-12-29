from __future__ import annotations

from typing import TYPE_CHECKING

from ..base import Feature

if TYPE_CHECKING:
    import typer


def _commands(app: typer.Typer) -> None:
    from .command import commands

    commands(app)


feature = Feature(
    "ci",
    "CI",
    "Runs the free checks in a pull request, so that only new findings fail.",
    commands=_commands,
)
