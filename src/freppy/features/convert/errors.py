from __future__ import annotations

from ...parts.errors import PartError


class ConvertError(PartError):
    """Why a part cannot be read or written, in words for people."""
