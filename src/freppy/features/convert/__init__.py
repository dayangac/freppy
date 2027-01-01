from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    name="convert",
    title="Parts",
    about="Turns a component from one format into another and proves that the copper is the same",
    router=late(__name__, "routes:make_router"),
    commands=late(__name__, "command:add"),
    actions=late(__name__, "action:actions"),
)
