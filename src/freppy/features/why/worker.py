from __future__ import annotations

import gzip
import os
import signal
import sys
import threading
from pathlib import Path

from ...models import Candidate
from .hunt import Hunt
from .model import Case, Offer, Report


def _end_with_parent() -> None:
    """The other end of stdin is the caller. When it goes, so do we, the search and KiCad."""
    sys.stdin.buffer.read()
    os.killpg(os.getpgrp(), signal.SIGKILL)


def _write(path: Path, data: bytes) -> None:
    part = path.with_name(f"{path.name}.part")
    part.write_bytes(data)
    os.replace(part, path)


def main(folder: Path) -> int:
    threading.Thread(target=_end_with_parent, daemon=True).start()
    case = Case.model_validate_json((folder / "case.json").read_bytes())

    def say(report: Report) -> None:
        _write(folder / "report.json", report.model_dump_json().encode())

    def keep(offer: Offer, made: Candidate) -> None:
        _write(folder / f"{offer.id}.json.gz", gzip.compress(made.model_dump_json().encode(), 5))

    try:
        Hunt(case, say, keep).run()
    except Exception as exc:  # noqa: BLE001
        (folder / "error.txt").write_text(f"{exc}" or type(exc).__name__, encoding="utf-8")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
