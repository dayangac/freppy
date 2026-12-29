from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ...engine.store import write_atomic
from .model import Entry

MOST_ENTRIES = 2000
MOST_BYTES = 1_000_000
_lock = threading.Lock()


class Saved(BaseModel):
    digest: str = ""
    entries: dict[str, Entry] = Field(default_factory=dict)


class Entries:
    """What the person ticked and measured, one file for each board."""

    def __init__(self, root: Path, key: str) -> None:
        self.path = (
            root / ".freppy" / "bringup" / f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.json"
        )

    def read(self) -> Saved:
        try:
            if self.path.stat().st_size > MOST_BYTES:
                raise ValueError("the saved entries are too large to read")
            return Saved.model_validate_json(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return Saved()
        except (ValidationError, UnicodeDecodeError):
            raise ValueError(f"the saved entries cannot be read: {self.path}") from None

    def set(self, step: str, entry: Entry, digest: str) -> Saved:
        with _lock:
            saved = self.read()
            if entry.done or entry.value is not None:
                saved.entries[step] = entry
            else:
                saved.entries.pop(step, None)
            if len(saved.entries) > MOST_ENTRIES:
                raise ValueError("too many entries for one board")
            # The old digest stays while old entries are there, so that a changed board is noticed.
            if not saved.digest or set(saved.entries) <= {step}:
                saved.digest = digest
            self._write(saved)
            return saved

    def clear(self) -> None:
        with _lock:
            self.path.unlink(missing_ok=True)

    def _write(self, saved: Saved) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(
            self.path, json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=1)
        )
