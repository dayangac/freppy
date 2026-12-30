from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path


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


def usual_folders() -> list[str]:
    """Where installers and package managers put a program, also if PATH does not name it.

    An app that was not started from a terminal gets a short PATH.
    """
    home, env = Path.home(), os.environ
    if sys.platform == "win32":
        local = Path(env.get("LOCALAPPDATA") or home / "AppData/Local")
        found = [
            home / ".local/bin", local / "Programs/OpenAI/Codex/bin", local / "agy/bin",
            local / "Microsoft/WinGet/Links", Path(env.get("APPDATA") or home / "AppData/Roaming") / "npm",
        ]  # fmt: skip
    else:
        nodes = sorted(home.glob(".nvm/versions/node/*/bin"), key=_numbers, reverse=True)
        found = [
            home / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
            Path("/home/linuxbrew/.linuxbrew/bin"), Path("/usr/bin"), home / ".npm-global/bin",
            home / ".volta/bin", home / ".bun/bin", *nodes,
        ]  # fmt: skip
    chosen = env.get("CODEX_INSTALL_DIR")
    return [str(p) for p in ([Path(chosen)] if chosen else []) + found]


def _numbers(path: Path) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", path.parent.name)]


def find_program(name: str) -> str | None:
    """The full path of a program: on PATH, or else in one of the usual folders."""
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(usual_folders()))


def beside(exe: str, env: dict[str, str]) -> dict[str, str]:
    """The environment with the program's own folder on PATH, where its interpreter may be."""
    folder, path = os.path.dirname(exe), env.get("PATH", "")
    if folder in path.split(os.pathsep):
        return env
    return env | {"PATH": folder + (os.pathsep + path if path else "")}
