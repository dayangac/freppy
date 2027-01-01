from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "workers",
    "Models",
    "Which model does which job, and the rules of the project",
    router=late(__name__, "router:make_router"),
    commands=late(__name__, "commands:add_commands"),
    actions=late(__name__, "actions:ACTIONS"),
)
