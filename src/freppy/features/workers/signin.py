from __future__ import annotations

import asyncio
import contextlib
import re
import tempfile
from typing import Any
from urllib.parse import urlsplit

from ...engine.errors import Conflict
from ...review.worker import _ended, _kill
from ...system import beside, find_program
from .health import probe
from .programs import PROGRAMS, Program, environment
from .settings import load_settings

LIMIT = 300
MOST_READ = 64_000
# It must be followed by something else, or its end may still be on the way.
_ADDRESS = re.compile(
    rb"(https://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]{1,4000})[^A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]"
)


def sign_in_page(printed: bytes, hosts: tuple[str, ...]) -> str:
    """The first address on one of the maker's own hosts in what a program printed."""
    for found in _ADDRESS.findall(printed):
        address = found.decode()
        with contextlib.suppress(ValueError):
            if urlsplit(address).netloc in hosts:
                return address
    return ""


class SignIn:
    """Runs a program's own sign-in command, one at a time.

    Of what it prints, only the address of the maker's page is kept, and only while it runs.
    """

    def __init__(self) -> None:
        self.task: asyncio.Task[None] | None = None
        self.worker: str | None = None
        self.problem = ""
        self.address = ""

    def view(self) -> dict[str, Any]:
        running = self.task is not None and not self.task.done()
        address = self.address if running else ""
        return {"worker": self.worker, "running": running, "problem": self.problem,
                "address": address}  # fmt: skip

    def start(self, worker: str) -> dict[str, Any]:
        program = PROGRAMS.get(worker)
        if program is None or (program.optional and not load_settings().antigravity):
            raise ValueError("this one cannot be signed in from here")
        if self.view()["running"]:
            raise Conflict("Another sign-in is open. Finish or cancel it first.")
        self.worker, self.problem, self.address = worker, "", ""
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
        exe = find_program(program.exe)
        if exe is None:
            raise FileNotFoundError(program.exe)
        with tempfile.TemporaryDirectory(prefix="signin-", ignore_cleanup_errors=True) as tmp:
            # An open, silent input: a program that offers to take a code there must not see its end.
            proc = await asyncio.create_subprocess_exec(
                exe, *program.sign_in[1:], stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=tmp,
                env=beside(exe, environment(program.worker, browser=True)),
                start_new_session=True,
            )  # fmt: skip
            listening = asyncio.create_task(self._listen(proc.stdout, program.sign_in_hosts))
            try:
                async with asyncio.timeout(LIMIT):
                    await _ended(proc)
            except TimeoutError:
                return False
            finally:
                listening.cancel()
                self.address = ""
                await _kill(proc)
        return True

    async def _listen(self, stream: asyncio.StreamReader, hosts: tuple[str, ...]) -> None:
        printed = b""
        while part := await stream.read(4096):
            if hosts and not self.address and len(printed) < MOST_READ:
                printed += part
                self.address = sign_in_page(printed, hosts)
