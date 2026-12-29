from __future__ import annotations

from typing import Any

from ..base import Feature


def _router(engine: Any) -> Any:
    from .router import make_router

    return make_router(engine)


def _commands(app: Any) -> None:
    from .commands import add_commands

    add_commands(app)


def _actions() -> dict[str, Any]:
    from .actions import ACTIONS

    return ACTIONS


feature = Feature(
    "workers", "Models", "Which model does which job, and the rules of the project",
    router=_router, commands=_commands, actions=_actions,
)  # fmt: skip
