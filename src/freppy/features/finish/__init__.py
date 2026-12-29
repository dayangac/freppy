from __future__ import annotations

from ..base import Feature


def _router(engine):
    from .router import make_router

    return make_router(engine)


def _commands(app) -> None:
    from .command import add

    add(app)


def _actions():
    from .actions import make_actions

    return make_actions()


feature = Feature(
    name="finish",
    title="Finish",
    about="Routes what is open, adds ground vias and tidies texts, on a copy of the board.",
    router=_router,
    commands=_commands,
    actions=_actions,
)
