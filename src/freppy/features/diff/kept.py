from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING

from ...ingest.errors import IngestError
from ...ingest.kicad_cli import _user_config, find_kicad_cli, kicad_version
from ...models import Finding
from .sources import Loaded, files_digest, free_findings

if TYPE_CHECKING:
    from ...engine import Engine

KEEP = 16
_kept: OrderedDict[str, tuple[list[Finding], list[str]]] = OrderedDict()
_lock = Lock()


def _kicad() -> list[str]:
    """The KiCad that checks, and the libraries that the user gave it."""
    try:
        cli = find_kicad_cli()
        version = kicad_version(cli)
    except (IngestError, OSError):
        return []
    folder = _user_config(".".join(version.split(".")[:2]))
    out = [str(cli), version]
    for name in ("sym-lib-table", "fp-lib-table"):
        try:
            out.append(hashlib.sha256((folder / name).read_bytes()).hexdigest())
        except OSError:
            out.append("")
    try:
        # KiCad writes the rest of this file all the time, and none of it decides a finding.
        common = json.loads((folder / "kicad_common.json").read_bytes())
        out.append(json.dumps(common["environment"]["vars"], sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError):
        out.append("")
    return out


def digest_of(engine: Engine, side: Loaded) -> str | None:
    """Everything that decides the free findings. None if they must not be kept.

    The checks themselves are not in it, because what is kept ends with the process.
    """
    if side.path is None:
        limits = side.machine.model_dump_json() if side.machine else ""
        content = side.design.model_dump_json() + limits
    elif (content := side.digest) is None:
        return None
    rules = engine.modules.rules()
    parts = [content, rules.model_dump_json() if rules else "", *_kicad()]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def kept_findings(engine: Engine, side: Loaded) -> tuple[list[Finding], list[str]]:
    """The free findings, from memory if the same files were checked before in the same way."""
    key = digest_of(engine, side)
    if key:
        with _lock:
            if known := _kept.get(key):
                _kept.move_to_end(key)
                return known
    found = free_findings(engine, side)
    # KiCad reads the files itself, and they may have been saved since the design was read.
    if side.path and side.digest != files_digest(side.design, side.path):
        key = None
    # A check that did not run may work next time.
    if key and not found[1]:
        with _lock:
            _kept[key] = found
            while len(_kept) > KEEP:
                _kept.popitem(last=False)
    return found
