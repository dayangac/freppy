from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from ..models import PartShape
from .errors import PartError

_DATA = Path(__file__).with_name("legacy_parts.json")


@lru_cache(maxsize=1)
def table() -> dict[str, dict]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def load_legacy(name: str) -> PartShape:
    entry = table().get(name)
    if entry is None:
        raise PartError(f"no legacy part named {name[:80]!r}")
    return PartShape.model_validate(entry["shape"])
