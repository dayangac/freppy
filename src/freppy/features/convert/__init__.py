from __future__ import annotations

from ..base import Feature


def _router(engine):
    from .routes import make_router

    return make_router(engine)


def _commands(app) -> None:
    from .command import add

    add(app)


def _actions():
    from .action import actions

    return actions()


feature = Feature(
    name="convert",
    title="Parts",
    about="Turns a component from one format into another and proves that the copper is the same",
    router=_router,
    commands=_commands,
    actions=_actions,
)
