from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from pydantic import ValidationError

from ..diff.revisions import GitError, commit_of, read_file
from .model import Accepted, Baseline, Checked

NAME = "freppy-baseline.json"
MAX_BYTES = 10_000_000


def parse(content: bytes, where: str) -> Baseline:
    if len(content) > MAX_BYTES:
        raise ValueError(f"{where} is too large")
    try:
        return Baseline.model_validate_json(content)
    except ValidationError as exc:
        first = exc.errors()[0]
        place = ".".join(map(str, first["loc"]))
        raise ValueError(f"{where} is not a baseline: {place}: {first['msg']}") from None


def read(path: Path) -> Baseline:
    try:
        return parse(path.read_bytes(), path.name)
    except FileNotFoundError:
        return Baseline()


def read_at(path: Path, revision: str) -> Baseline:
    """The baseline as it was at a revision; empty if there was none."""
    folder = path.parent
    commit_of(folder, revision)
    try:
        return parse(read_file(path, revision), f"{path.name} at {revision}")
    except GitError as exc:
        if "does not exist" in str(exc):
            return Baseline()
        raise


def write(path: Path, baseline: Baseline) -> None:
    entries = sorted(baseline.accepted, key=lambda a: (a.design, a.rule, a.id))
    data = {
        "version": 1,
        "accepted": [e.model_dump(mode="json", exclude_none=True) for e in entries],
    }
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    with tempfile.TemporaryDirectory(prefix=".freppy-", dir=path.parent) as folder:
        part = Path(folder) / path.name
        part.write_text(text, encoding="utf-8")
        os.replace(part, path)


def accept(baseline: Baseline, found: list[Checked], ids: list[str], reason: str) -> list[Accepted]:
    """Add findings by id, or all new ones for `all`. Returns what was added."""
    if not reason.strip():
        raise ValueError("an accepted finding needs a reason")
    fresh = [(d, i.finding) for d in found for i in d.items if i.state == "new"]
    known = {f.id for _, f in fresh}
    if missing := [i for i in ids if i != "all" and i not in known]:
        raise ValueError(f"no new finding has the id {missing[0]}")
    added = [
        Accepted(design=d.design, id=f.id, rule=f.rule, severity=f.severity, title=f.title,
                 places=f.locations, reason=reason)
        for d, f in fresh
        if "all" in ids or f.id in ids
    ]  # fmt: skip
    baseline.accepted += added
    return added
