from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from typing import Any

import httpx
from pydantic import Field

from ...models import BuildConfig, ChatConfig, Model, RunConfig, Usage, WorkerChoice
from ...review.worker import CallFailed, run_program
from ...system import beside, find_program
from .choose import SHIPPED
from .http import Refused, fetch
from .programs import PROGRAMS, SWITCHED_OFF, environment, older, version_in
from .settings import HTTP, Endpoint, Place, Settings, load_settings

PROBE_SECONDS = 15
KEPT_SECONDS = 60
WAITING_SECONDS = 3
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
    version: str | None = None
    too_old: bool = False
    off: str = ""

    @property
    def ready(self) -> bool:
        usable = self.installed and not self.too_old and not self.off
        return usable and self.signed_in is not False and self.reachable is not False

    @property
    def state(self) -> str:
        """The one state that the page and the terminal show."""
        if self.off:
            return "Switched off"
        if not self.installed:
            return "Not installed"
        if self.reachable is False:
            return "Does not answer"
        if self.too_old:
            return "Too old"
        if self.kind == "address":
            if self.signed_in is False:
                return "Key missing or refused"
            return "Not contacted yet" if self.reachable is None else "Connected"
        return "Not signed in" if self.signed_in is False else "Connected"

    def shown(self) -> dict[str, Any]:
        return self.model_dump() | {"ready": self.ready, "state": self.state}


async def _output(worker: str, args: list[str]) -> tuple[bytes, int | None]:
    with tempfile.TemporaryDirectory(prefix="worker-") as tmp:
        out, err, code = await run_program(
            args, "", cwd=tmp, env=beside(args[0], environment(worker)), limit=PROBE_SECONDS, label="health",
            lost=Usage(),
        )  # fmt: skip
        return out or err, code


async def _program(name: str, signed_in: Any, **more: Any) -> WorkerState:
    program = PROGRAMS[name]
    state = WorkerState(
        worker=name, title=program.title, kind="program", model_runs="internet",
        **more,
    )  # fmt: skip
    exe = find_program(program.exe)
    state.installed = exe is not None
    if program.optional and not load_settings().antigravity:
        state.off = state.problem = SWITCHED_OFF
        return state
    if exe is None:
        state.problem = "The program is not on this computer."
        return state
    try:
        out, code = await _output(name, [exe, "--version"])
        state.version = version_in(out.decode(errors="replace"))
        if code or state.version is None:
            raise ValueError("no version")
        text, _ = await _output(name, [exe, *program.help_args])
        options = set(re.findall(rb"--[a-z][a-z-]*", text))
        lacking = any(need.encode() not in options for need in program.needs)
        if lacking or older(state.version, program.oldest):
            state.too_old, state.problem = True, "Update it, then check again."
            return state
        # Its own command, so that nobody here has to open its credential files.
        await signed_in(exe, state)
    except (CallFailed, OSError, ValueError, KeyError, TypeError, AttributeError):
        state.reachable = False
        state.problem = "The program is here, but did not answer as expected."
        return state
    if state.signed_in is False:
        state.problem = f"Sign in with: {' '.join(program.sign_in)}"
    return state


async def _claude() -> WorkerState:
    async def signed_in(exe: str, state: WorkerState) -> None:
        out, _ = await _output("claude-cli", [exe, "auth", "status"])
        state.signed_in = bool(json.loads(out)["loggedIn"])

    return await _program("claude-cli", signed_in, price="known", models=[SHIPPED.model])


async def _codex() -> WorkerState:
    async def signed_in(exe: str, state: WorkerState) -> None:
        _, code = await _output("codex-cli", [exe, "login", "status"])
        if code not in (0, 1):
            raise ValueError("no login status")
        state.signed_in = code == 0
        out, _ = await _output("codex-cli", [exe, "debug", "models", "--bundled"])
        listed = json.loads(out)["models"]
        state.models = [str(m["slug"]) for m in listed if m.get("visibility") == "list"]

    return await _program("codex-cli", signed_in)


async def _agy() -> WorkerState:
    async def signed_in(exe: str, state: WorkerState) -> None:
        _, code = await _output("agy-cli", [exe, "login", "--status"])
        if code not in (0, 1):
            raise ValueError("no login status")
        state.signed_in = code == 0
        if state.signed_in:
            out, _ = await _output("agy-cli", [exe, "models"])
            state.models = re.findall(
                r"^([a-z0-9][\w.-]{2,80})\s", out.decode(errors="replace"), re.MULTILINE
            )

    return await _program("agy-cli", signed_in)


async def account(worker: str) -> str:
    """The plan or account that a program tells about itself. For the page only, never kept."""
    state = _seen[worker][1] if worker in _seen else None
    exe = find_program(PROGRAMS[worker].exe) if worker in PROGRAMS else None
    if exe is None or state is None or not state.ready:
        return ""
    ask = {"claude-cli": ["auth", "status"], "codex-cli": ["login", "status"],
           "agy-cli": ["usage", "--json"]}  # fmt: skip
    try:
        out, _ = await _output(worker, [exe, *ask[worker]])
        told = _TOLD[worker](out.decode(errors="replace"))
    except (CallFailed, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return ""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", told).strip()[:120]


def _claude_told(text: str) -> str:
    said = json.loads(text)
    plan = said.get("subscriptionType")
    return ", ".join(str(x) for x in (said.get("email"), plan and f"plan {plan}") if x)


def _codex_told(text: str) -> str:
    # With a key, its line also holds a part of the key.
    return "an API key" if "API key" in text else "ChatGPT" if "ChatGPT" in text else ""


def _agy_told(text: str) -> str:
    group = json.loads(text)["command"]["data"]["groups"][0]
    left = [f"{b['name']} {b['remaining_fraction']:.0%}" for b in group["buckets"]]
    return ", ".join([group["name"], *left])


_TOLD = {"claude-cli": _claude_told, "codex-cli": _codex_told, "agy-cli": _agy_told}


def _endpoint(name: str, endpoint: Endpoint) -> WorkerState:
    """What is known without sending anything to the address."""
    missing = bool(endpoint.key_env) and endpoint.key() is None
    return WorkerState(
        worker=HTTP + name, title=name, kind="address", address=endpoint.address,
        key_env=endpoint.key_env, signed_in=not missing if endpoint.key_env else None,
        price="known" if endpoint.priced else "unknown", model_runs=endpoint.place,
        problem=f"The variable {endpoint.key_env} is not set." if missing else "",
    )  # fmt: skip


async def probe(name: str) -> WorkerState:
    """The state of a program right now."""
    state = await {"codex-cli": _codex, "claude-cli": _claude, "agy-cli": _agy}[name]()
    _seen[name] = time.monotonic(), state
    return state


async def list_workers(
    settings: Settings, *, fresh: bool = False, waiting: bool = False
) -> list[WorkerState]:
    """Every worker. Programs are asked for their state; addresses are not contacted.

    `waiting` asks again soon, but only those that are not ready yet.
    """

    async def kept(name: str) -> WorkerState:
        at, state = _seen.get(name, (0.0, None))
        if fresh or state is None:
            return await probe(name)
        switched = PROGRAMS[name].optional and bool(state.off) == settings.antigravity
        limit = WAITING_SECONDS if waiting and not state.ready else KEPT_SECONDS
        return await probe(name) if switched or time.monotonic() - at > limit else state

    programs = await asyncio.gather(*(kept(name) for name in PROGRAMS))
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
    company = {"codex-cli": "at OpenAI, ", "agy-cli": "at Google, "}.get(choice.worker, "")
    return f"{choice.model} {company}through {choice.worker} (internet)"


SENT = "Your words, the circuit, its parts and datasheet text go to"


def places(config: RunConfig | BuildConfig | ChatConfig) -> list[str]:
    """What is sent to whom, one line for each model other than the shipped one."""
    used = [WorkerChoice(worker=config.worker, model=config.model), *config.jobs.values()]
    settings = load_settings()
    return list(dict.fromkeys(f"{SENT} {where(c, settings)}" for c in used if c != SHIPPED))
