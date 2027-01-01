from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "swap",
    "Swap a part",
    "Compares a part of the board with the one you have, pin by pin, and makes a new version with it.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
