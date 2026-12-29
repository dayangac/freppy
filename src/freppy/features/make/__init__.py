from __future__ import annotations

from ..base import Feature


def _router(engine):
    from .router import make_router

    return make_router(engine)


def _commands(app) -> None:
    from .commands import make_commands

    make_commands(app)


def _actions():
    from .actions import make_actions

    return make_actions()


feature = Feature(
    name="make",
    title="Make",
    about="Files to mill or laser a board: pictures for mods, G-code and Roland RML.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
