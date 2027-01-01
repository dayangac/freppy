from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "why",
    "Why it failed",
    "Says why a board could not be finished, and offers changes that were tried and passed.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
