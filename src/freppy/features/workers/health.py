from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
from typing import Any

import httpx
from pydantic import Field

from ...models import BuildConfig, ChatConfig, Model, RunConfig, Usage, WorkerChoice
from ...review.worker import CallFailed, run_program
from .choose import SHIPPED
from .codex import child_env
from .http import Refused, fetch
from .settings import HTTP, PROGRAMS, Endpoint, Place, Settings, load_settings

PROBE_SECONDS = 15
KEPT_SECONDS = 60
MAX_MODELS = 300
_seen: dict[str, tuple[float, WorkerState]] = {}


class WorkerState(Model):
    """`signed_in` and `reachable` are None when that is not known or was not asked."""

    worker: str
    title: str
    kind: str
    installed: bool = True
    signed_in: bool | None = None
    reachable: bool | None = None
    models: list[str] = Field([])
    price: str = "unknown"
    model_runs: str
    address: str | None = None
    key_env: str | None = None
    problem: str = ""

    @property
    def ready(self) -> bool:
        return self.installed and self.signed_in is not False and self.reachable is not False


async def _output(args: list[str]) -> tuple[bytes, int | None]:
    with tempfile.TemporaryDirectory(prefix="worker-") as tmp:
        env = child_env() if os.path.basename(args[0]).startswith("codex") else dict(os.environ)
        out, err, code = await run_program(
            args, "", cwd=tmp, env=env, limit=PROBE_SECONDS, label="health", lost=Usage()
        )
        return out or err, code


async def _claude() -> WorkerState:
    state = WorkerState(
        worker="claude-cli", title="Claude CLI", kind="program", price="known",
        model_runs="internet", models=[SHIPPED.model],
    )  # fmt: skip
    if (exe := shutil.which(PROGRAMS["claude-cli"])) is None:
        return state.model_copy(update={"installed": False, "problem": "The program is not here."})
    try:
        out, _ = await _output([exe, "auth", "status"])
        state.signed_in = bool(json.loads(out)["loggedIn"])
    except (CallFailed, OSError, ValueError, KeyError, TypeError):
        state.problem = "It did not say whether it is signed in."
    if state.signed_in is False:
        state.problem = "Not signed in. Run: claude auth login"
    return state


async def _codex() -> WorkerState:
    state = WorkerState(
        worker="codex-cli", title="Codex CLI", kind="program", model_runs="internet"
    )
    if (exe := shutil.which(PROGRAMS["codex-cli"])) is None:
        return state.model_copy(update={"installed": False, "problem": "The program is not here."})
    try:
        # Its own command, so that nobody here has to open its credential files.
        _, code = await _output([exe, "login", "status"])
        state.signed_in = code == 0
        out, _ = await _output([exe, "debug", "models", "--bundled"])
        listed = json.loads(out)["models"]
        state.models = [str(m["slug"]) for m in listed if m.get("visibility") == "list"]
    except (CallFailed, OSError, ValueError, KeyError, TypeError, AttributeError):
        state.problem = "It did not answer as expected."
    if state.signed_in is False:
        state.problem = "Not signed in. Run: codex login"
    return state


def _endpoint(name: str, endpoint: Endpoint) -> WorkerState:
    """What is known without sending anything to the address."""
    missing = bool(endpoint.key_env) and endpoint.key() is None
    return WorkerState(
        worker=HTTP + name, title=name, kind="address", address=endpoint.address,
        key_env=endpoint.key_env, signed_in=not missing if endpoint.key_env else None,
        price="known" if endpoint.priced else "unknown", model_runs=endpoint.place,
        problem=f"The variable {endpoint.key_env} is not set." if missing else "",
    )  # fmt: skip


async def list_workers(settings: Settings, *, fresh: bool = False) -> list[WorkerState]:
    """Every worker. Programs are asked for their state; addresses are not contacted."""

    async def kept(name: str, probe: Any) -> WorkerState:
        at, state = _seen.get(name, (0.0, None))
        if fresh or state is None or time.monotonic() - at > KEPT_SECONDS:
            state = await probe()
            _seen[name] = time.monotonic(), state
        return state

    programs = await asyncio.gather(kept("claude", _claude), kept("codex", _codex))
    return [*programs, *(_endpoint(n, e) for n, e in sorted(settings.endpoints.items()))]


async def check_endpoint(
    name: str, endpoint: Endpoint, *, transport: httpx.AsyncBaseTransport | None = None
) -> WorkerState:
    """Ask the address for its models. Only after the user has seen the address."""
    state = _endpoint(name, endpoint)
    try:
        async with asyncio.timeout(PROBE_SECONDS):
            body = await fetch(endpoint, "GET", "/models", transport=transport)
        found = [m["id"] for m in body["data"] if isinstance(m["id"], str)]
        state.models = sorted(m[:200] for m in found)[:MAX_MODELS]
        state.reachable = True
        if not found:
            state.problem = "It answers, but has no model loaded."
    except Refused as exc:
        state.reachable = True
        if exc.status in (401, 403):
            state.signed_in = False
        state.problem = str(exc)
    except (KeyError, TypeError):
        state.reachable, state.problem = True, "It answers, but not with a list of models."
    except TimeoutError:
        state.reachable, state.problem = False, "No answer in time."
    except (CallFailed, ConnectionError) as exc:
        state.reachable, state.problem = False, str(exc)
    return state


def where(choice: WorkerChoice, settings: Settings) -> str:
    """One line that says where the texts of a job are sent."""
    endpoint = settings.endpoints.get(choice.worker.removeprefix(HTTP))
    if choice.worker.startswith(HTTP) and endpoint:
        place: Place = endpoint.place
        return f"{choice.model} at {endpoint.address} ({place})"
    company = "at OpenAI, " if choice.worker == "codex-cli" else ""
    return f"{choice.model} {company}through {choice.worker} (internet)"


SENT = "Your words, the circuit, its parts and datasheet text go to"


def places(config: RunConfig | BuildConfig | ChatConfig) -> list[str]:
    """What is sent to whom, one line for each model other than the shipped one."""
    used = [WorkerChoice(worker=config.worker, model=config.model), *config.jobs.values()]
    settings = load_settings()
    return list(dict.fromkeys(f"{SENT} {where(c, settings)}" for c in used if c != SHIPPED))
