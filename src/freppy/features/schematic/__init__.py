from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "schematic",
    "Schematic",
    "Draws a KiCad schematic for a board and shows the sheets of a design.",
    router=late(__name__, "router:make_router"),
    commands=late(__name__, "command:add"),
    actions=late(__name__, "actions:actions"),
)
