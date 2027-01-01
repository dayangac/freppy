from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "blocks",
    "Blocks",
    "Ready circuit blocks with the document and page behind each value.",
    router=late(__name__, "router:router"),
    commands=late(__name__, "command:commands"),
    actions=late(__name__, "actions:actions"),
)
