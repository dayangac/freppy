from __future__ import annotations

import os
import sys
from pathlib import Path

VARIABLE = "FREPPY_CACHE"


def user_cache() -> Path:
    """Where public datasheets and facts from them are kept for all workspaces of a user."""
    if chosen := os.environ.get(VARIABLE):
        return Path(chosen).expanduser().absolute()
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library/Caches/freppy"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / "freppy/Cache"
    # The XDG specification says to ignore relative paths.
    base = Path(os.environ.get("XDG_CACHE_HOME") or "")
    return (base if base.is_absolute() else home / ".cache") / "freppy"
