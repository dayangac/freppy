from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from typing import Any

from ...engine.errors import Conflict
from ...review.worker import _kill
from .health import probe
from .programs import PROGRAMS, Program, environment

LIMIT = 300


class SignIn:
    """Runs a program's own sign-in command, one at a time. What it prints is never read."""

    def __init__(self) -> None:
        self.task: asyncio.Task[None] | None = None
        self.worker: str | None = None
        self.problem = ""

    def view(self) -> dict[str, Any]:
        running = self.task is not None and not self.task.done()
        return {"worker": self.worker, "running": running, "problem": self.problem}

    def start(self, worker: str) -> dict[str, Any]:
        program = PROGRAMS.get(worker)
        if program is None or program.off or not program.sign_in:
            raise ValueError("this one cannot be signed in from here")
        if self.view()["running"]:
            raise Conflict("Another sign-in is open. Finish or cancel it first.")
        self.worker, self.problem = worker, ""
        self.task = asyncio.create_task(self._run(program))
        return self.view()

    async def cancel(self) -> dict[str, Any]:
        if self.task and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.problem = "Cancelled."
        return self.view()

    async def _run(self, program: Program) -> None:
        try:
            before = await probe(program.worker)
            # Signing in again would replace the account that is in use.
            if before.signed_in is not False:
                self.problem = "" if before.ready else before.problem
                return
            ended = await self._sign_in(program)
            after = await probe(program.worker)
        except OSError:
            self.problem = "The program could not be started."
            return
        if not after.ready:
            self.problem = (
                "Not signed in." if ended else f"No sign-in within {LIMIT // 60} minutes."
            )

    async def _sign_in(self, program: Program) -> bool:
        exe = shutil.which(program.exe)
        if exe is None:
            raise FileNotFoundError(program.exe)
        quiet = asyncio.subprocess.DEVNULL
        with tempfile.TemporaryDirectory(prefix="signin-", ignore_cleanup_errors=True) as tmp:
            # An open, silent input: a program that offers to take a code there must not see its end.
            proc = await asyncio.create_subprocess_exec(
                exe, *program.sign_in[1:], stdin=asyncio.subprocess.PIPE, stdout=quiet,
                stderr=quiet, cwd=tmp, env=environment(program.worker), start_new_session=True,
            )  # fmt: skip
            try:
                async with asyncio.timeout(LIMIT):
                    await proc.wait()
            except TimeoutError:
                return False
            finally:
                await _kill(proc)
        return True
