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
    name="order",
    title="Order",
    about="Files for a maker, what is not ready, a 3D view and a comparison of makers",
    router=_router,
    commands=_commands,
    actions=_actions,
)
