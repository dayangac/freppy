from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "mate",
    "Does it fit?",
    "Compares a connector of the board with the thing that plugs in: order, direction, voltage and place.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
