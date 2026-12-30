from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys


def lock_file(fd: int) -> None:
    """Lock an open file until it is closed. Raises BlockingIOError if someone else has it."""
    if sys.platform == "win32":
        import msvcrt

        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError(*exc.args) from None
        return
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def kill_tree(pid: int) -> None:
    """End a child that was started with `start_new_session`, and all that it has started."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def end_self() -> None:
    """The same for this process, from the inside."""
    kill_tree(os.getpid() if sys.platform == "win32" else os.getpgrp())
    os._exit(1)
