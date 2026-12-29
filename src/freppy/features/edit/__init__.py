from __future__ import annotations

from ..base import Feature


def _router(engine):
    from .router import edit_router

    return edit_router(engine)


def _actions():
    from .actions import ACTIONS

    return ACTIONS


feature = Feature(
    name="edit",
    title="Edit",
    about="Move, turn and lock parts by hand; only the affected tracks are routed again.",
    router=_router,
    actions=_actions,
)
