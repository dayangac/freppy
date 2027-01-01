from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    name="edit",
    title="Edit",
    about="Move, turn and lock parts by hand; only the affected tracks are routed again.",
    router=late(__name__, "router:edit_router"),
    actions=late(__name__, "actions:ACTIONS"),
)
