from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "firmware",
    "Does the code match?",
    "Reads the pins out of a firmware project and holds them against the board.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
