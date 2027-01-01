from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    name="make",
    title="Make",
    about="Files to mill or laser a board: pictures for mods, G-code and Roland RML.",
    router=late(__name__, "router:make_router"),
    commands=late(__name__, "commands:make_commands"),
    actions=late(__name__, "actions:make_actions"),
)
