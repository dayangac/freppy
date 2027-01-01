from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "plan",
    "Plan",
    "Shows what will be built and what it may cost, before a build spends money.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
