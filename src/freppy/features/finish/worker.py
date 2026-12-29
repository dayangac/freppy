from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path

from .model import Limits, Options
from .run import finish


def _end_with_parent() -> None:
    """The other end of stdin is the server. When it goes, so do we and KiCad."""
    sys.stdin.buffer.read()
    os.killpg(os.getpgrp(), signal.SIGKILL)


def main(folder: Path, source: Path) -> int:
    threading.Thread(target=_end_with_parent, daemon=True).start()
    options = Options.model_validate_json((folder / "options.json").read_bytes())
    limits = Limits.model_validate_json((folder / "limits.json").read_bytes())
    say = lambda text: print(text, flush=True)
    try:
        report = finish(source, folder / "work", options, say, limits)
    except Exception as exc:  # noqa: BLE001
        (folder / "error.txt").write_text(f"{exc}" or type(exc).__name__, encoding="utf-8")
        return 1
    part = folder / "report.part"
    part.write_text(report.model_dump_json(), encoding="utf-8")
    part.rename(folder / "report.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
