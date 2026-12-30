"""Usage: serve.py FOLDER PORT. Serves freppy until its input closes, then ends all it started."""

import contextlib
import functools
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

GRACE = 8.0
MARK = "\x1e"
children: list[subprocess.Popen] = []


def tell(kind: str, value: object) -> None:
    with contextlib.suppress(OSError, ValueError):
        print(f"{MARK}{kind} {value}", flush=True)


def _follow(start):
    """Tell the app each child, because children in sessions of their own would outlive a crash."""

    @functools.wraps(start)
    def started(self, args, *more, **named):
        start(self, args, *more, **named)
        children[:] = [c for c in children if c.returncode is None] + [self]
        words = args if isinstance(args, (list, tuple)) else ()
        work = any(
            isinstance(w, str) and w.startswith("freppy.") and w.endswith(".worker") for w in words
        )
        tell("work" if work else "child", self.pid)

    return started


def end_children() -> None:
    for child in children.copy():
        if child.poll() is not None:
            continue
        with contextlib.suppress(OSError):
            if sys.platform != "win32" and os.getpgid(child.pid) == child.pid:
                os.killpg(child.pid, signal.SIGKILL)
            else:
                child.kill()


def end_hard() -> None:
    end_children()
    if sys.platform != "win32" and os.getpgrp() == os.getpid():
        os.killpg(os.getpgrp(), signal.SIGKILL)
    os._exit(1)


def watch(line: int) -> None:
    """The input closes when the app goes away, also if it crashed or was killed."""
    with contextlib.suppress(OSError):
        while os.read(line, 1024):
            pass
    if sys.platform == "win32":
        signal.raise_signal(signal.SIGINT)
    else:
        os.kill(os.getpid(), signal.SIGINT)
    time.sleep(GRACE)
    end_hard()


def main() -> None:
    folder, port = Path(sys.argv[1]), int(sys.argv[2])
    line = os.dup(0)
    # No child may hold or read the line to the app.
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    threading.Thread(target=watch, args=(line,), daemon=True).start()
    subprocess.Popen.__init__ = _follow(subprocess.Popen.__init__)
    try:
        from freppy.cli import gui

        gui(folder, port=port, browser=False, dev_origin=None)
    except KeyboardInterrupt:
        pass
    finally:
        end_children()


if __name__ == "__main__":
    main()
