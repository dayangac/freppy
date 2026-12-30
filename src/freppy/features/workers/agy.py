from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from ...models import Usage
from ...review.schema import errors
from ...review.worker import CallFailed, InvalidOutput, Reply, RetryingWorker, run_program
from ...system import beside, find_program
from .answers import extract
from .attach import with_files

AGENT = "freppy-reader"
# Its documented switches for an agent without tools and without the user's own additions.
AGENT_FILE = f"""---
name: {AGENT}
description: Answers one complete task from the text in the message.
tools: []
excludeDefaultComponents: true
inheritCustomizations: false
mainAgent: true
subagent: false
commandExecutionPolicy: "off"
---
# Task

"""
DENY = (
    "command(*)", "unsandboxed(*)", "read_file(*)", "write_file(*)", "read_url(*)",
    "execute_url(*)", "download_url(*)", "mcp(*)",
)  # fmt: skip
ENV = (
    "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    # Linux keeps the sign-in in a keyring that is reached through these.
    "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
)  # fmt: skip
HARMLESS = {"user_input", "agent_response", "checkpoint"}
# A refused tool ends with exit code 0 and a notice that names the tool or the rule to allow it.
_REFUSED = re.compile(
    r"\b(?:command|read_file|write_file|read_url|execute_url|download_url|mcp)\("
    r"|\b(?:tool|action)s?\b.*\b(?:denied|refused|not permitted)\b",
    re.IGNORECASE,
)
_HIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def agy_env() -> dict[str, str]:
    kept = {k: v for k in ENV if (v := os.environ.get(k)) is not None}
    return kept | {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"}


def _settings(folder: Path) -> dict[str, Any]:
    return {
        "agentMode": "",
        "toolPermission": "strict",
        "allowNonWorkspaceAccess": False,
        "enableTerminalSandbox": True,
        "disableSlashCommands": True,
        "useG1Credits": False,
        "permissions": {"allow": [], "ask": [], "deny": list(DENY)},
        # Without this the agent file in the folder is not found.
        "trustedWorkspaces": sorted({str(folder), str(folder.resolve())}),
    }


class AgyCliWorker(RetryingWorker):
    """Calls the Antigravity CLI headless, as an agent without tools. It tells tokens but no price."""

    def __init__(
        self, model: str, *, timeout: float = 600, executable: str = "agy", retries: int = 1
    ):
        super().__init__(model, timeout=timeout, retries=retries)
        self.executable = executable

    async def _once(
        self, prompt: str, schema: dict[str, Any], system: str, files: list[Path], label: str
    ) -> Reply:
        prompt = await asyncio.to_thread(with_files, prompt, files)
        exe = find_program(self.executable)
        if exe is None:
            raise CallFailed(f"{self.executable} is not installed. See: freppy workers")
        with tempfile.TemporaryDirectory(prefix="worker-", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp) / "empty"
            agent = work / ".agents" / "agents" / f"{AGENT}.md"
            agent.parent.mkdir(parents=True)
            # `--json-schema` needs a tool of its own, and this agent is to have none.
            agent.write_text(
                f"{AGENT_FILE}{system}\n\nYou have no tools. Answer at once with one JSON object and "
                f"nothing else. It must follow this JSON schema:\n{json.dumps(schema)}\n",
                encoding="utf-8",
            )
            settings = Path(tmp) / "settings.json"
            settings.write_text(json.dumps(_settings(work)), encoding="utf-8")
            args = [
                exe,
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--settings", str(settings),
                "--agent", AGENT,
                "--model", self.model,
                "--disable-slash-commands",
                "--no-server",
            ]  # fmt: skip
            message = {"event": "user", "message": {"content": f"Task:\n{prompt}"}}
            out, err, code = await run_program(
                args, json.dumps(message) + "\n", cwd=str(work), env=beside(exe, agy_env()),
                limit=self.timeout, label=label, lost=Usage(calls=1, unpriced=1),
            )  # fmt: skip
        return _parse(out, err, code, schema, label or "call")


def _usage(result: dict[str, Any]) -> Usage:
    used = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    return Usage(
        # Cached tokens are not part of its input_tokens.
        input_tokens=(used.get("input_tokens") or 0) + (used.get("cache_read_tokens") or 0),
        output_tokens=used.get("output_tokens") or 0,
        calls=1,
        unpriced=1,
    )


def _parse(out: bytes, err: bytes, code: int | None, schema: dict[str, Any], where: str) -> Reply:
    result: dict[str, Any] = {}
    tools: list[str] = []
    for line in out.decode(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        step = event.get("step_update")
        if isinstance(step, dict) and step.get("step_type") not in HARMLESS:
            tools.append(str(step.get("tool_name") or step.get("step_type")))
        if isinstance(event.get("result"), dict):
            result = event["result"]
    usage = _usage(result)
    if tools or result.get("denied_actions") or _REFUSED.search(err.decode(errors="replace")):
        name = _HIDDEN.sub(" ", tools[0] if tools else "refused")[:40]
        raise CallFailed(f"{where}: the model used a tool ({name})", usage)
    if code or result.get("status") != "SUCCESS":
        why = str(result.get("error") or "") or err.decode(errors="replace").strip()[-300:]
        why = _HIDDEN.sub(" ", why)[:300] or "no answer"
        raise CallFailed(f"{where}: exit {code}: {why}", usage)
    data = extract(str(result.get("response") or ""), schema)
    if data is None:
        raise InvalidOutput(f"{where}: the reply is not a JSON object", usage)
    if problems := errors(data, schema):
        raise InvalidOutput(f"{where}: {'; '.join(problems[:5])}", usage)
    return Reply(data, usage)
