from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "watch",
    "Watch",
    "Runs the free checks again each time a design is saved, on a copy.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
