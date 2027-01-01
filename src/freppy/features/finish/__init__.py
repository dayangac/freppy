from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    name="finish",
    title="Finish",
    about="Routes what is open, adds ground vias and tidies texts, on a copy of the board.",
    router=late(__name__, "router:make_router"),
    commands=late(__name__, "command:add"),
    actions=late(__name__, "actions:make_actions"),
)
