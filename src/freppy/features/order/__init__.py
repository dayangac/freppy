from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    name="order",
    title="Order",
    about="Files for a maker, what is not ready, a 3D view and a comparison of makers",
    router=late(__name__, "routes:make_router"),
    commands=late(__name__, "command:add"),
    actions=late(__name__, "action:actions"),
)
