from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "diff",
    "Changes",
    "Compares two versions of a design: parts, nets, copper, edge, rules and findings.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
