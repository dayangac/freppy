from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "bringup",
    "Bring-up",
    "Makes the sheet for the first test of a board and the pin table for its firmware.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
