from __future__ import annotations

from ..base import Feature, late

feature = Feature(
    "ci",
    "CI",
    "Runs the free checks in a pull request, so that only new findings fail.",
    commands=late(__name__, "command:commands"),
)
