from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ...models import Usage
from ...review.schema import errors
from ...review.worker import CallFailed, InvalidOutput, Reply, RetryingWorker, run_program
from ...system import beside, find_program
from .answers import NotStrict, extract, strict, without_nulls
from .attach import with_files

# Every feature that gives the model a tool, a skill, a plugin or a memory.
OFF = (
    "shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories", "goals",
    "multi_agent", "browser_use", "browser_use_external", "browser_use_full_cdp_access",
    "computer_use", "in_app_browser", "image_generation", "view_image", "skill_search",
    "skill_mcp_dependency_install", "tool_suggest", "code_mode_host", "shell_snapshot",
    "sleep_tool", "remote_plugin", "workspace_dependencies", "tool_call_mcp_elicitation",
    "personality",
)  # fmt: skip
SETTINGS = (
    'approval_policy="never"',
    'web_search="disabled"',
    # The second wall, should a tool get through: no writing, no network, no home folder.
    'default_permissions="freppy"',
    'permissions.freppy={extends=":read-only",filesystem={"~"="deny"}}',
    "mcp_servers={}",
    "project_doc_max_bytes=0",
    "skills.include_instructions=false",
    "skills.bundled.enabled=false",
    "include_permissions_instructions=false",
    "include_environment_context=false",
    "include_apps_instructions=false",
    'history.persistence="none"',
    "check_for_update_on_startup=false",
)
ENV = (
    "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "CODEX_HOME", "CODEX_API_KEY",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "SYSTEMROOT", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
)  # fmt: skip
HARMLESS = {"agent_message", "reasoning", "error"}


def child_env() -> dict[str, str]:
    return {k: v for k in ENV if (v := os.environ.get(k)) is not None}


class CodexCliWorker(RetryingWorker):
    """Calls the Codex CLI without tools. It tells tokens but no price."""

    def __init__(
        self, model: str, *, timeout: float = 600, executable: str = "codex", retries: int = 1
    ):
        super().__init__(model, timeout=timeout, retries=retries)
        self.executable = executable

    def _args(self, exe: str, system: str, shape: Path | None) -> list[str]:
        settings = [*SETTINGS, f"developer_instructions={json.dumps(system)}"]
        return [
            exe, "exec",
            "--model", self.model,
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "--color", "never",
            *(a for name in OFF for a in ("--disable", name)),
            *(a for value in settings for a in ("-c", value)),
            *(("--output-schema", str(shape)) if shape else ()),
            "-",
        ]  # fmt: skip

    async def _once(
        self, prompt: str, schema: dict[str, Any], system: str, files: list[Path], label: str
    ) -> Reply:
        prompt = await asyncio.to_thread(with_files, prompt, files)
        exe = find_program(self.executable)
        if exe is None:
            raise CallFailed(f"{self.executable} is not installed or not on PATH")
        system = (
            f"{system}\n\nYou have no tools. Answer at once with one JSON object and nothing else."
        )
        with tempfile.TemporaryDirectory(prefix="worker-", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp) / "empty"
            work.mkdir()
            try:
                text, shape = json.dumps(strict(schema)), Path(tmp) / "schema.json"
                shape.write_text(text, encoding="utf-8")
            except NotStrict:
                shape = None
                system += f" It must follow this JSON schema:\n{json.dumps(schema)}"
            out, err, code = await run_program(
                self._args(exe, system.strip(), shape), prompt, cwd=str(work),
                env=beside(exe, child_env()), limit=self.timeout, label=label, lost=Usage(calls=1, unpriced=1),
            )  # fmt: skip
        return _parse(out, err, code, schema, label or "call")


def _usage(events: list[dict[str, Any]]) -> Usage:
    total = Usage(calls=1, unpriced=1)
    for event in events:
        if event.get("type") == "turn.completed":
            used = event.get("usage") or {}
            total.input_tokens += used.get("input_tokens") or 0
            total.output_tokens += used.get("output_tokens") or 0
    return total


def _parse(out: bytes, err: bytes, code: int | None, schema: dict[str, Any], where: str) -> Reply:
    events = []
    for line in out.decode(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict):
            events.append(event)
    usage, said, trouble = _usage(events), "", ""
    for event in events:
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        kind = item.get("type")
        if kind and kind not in HARMLESS:
            raise CallFailed(f"{where}: the model used a tool ({str(kind)[:40]})", usage)
        if kind == "agent_message" and event.get("type") == "item.completed":
            said = str(item.get("text") or "")
        if event.get("type") in ("error", "turn.failed"):
            found = event.get("message") or (event.get("error") or {}).get("message")
            trouble = str(found or trouble)[:300]
    if code or not said:
        why = trouble or err.decode(errors="replace").strip()[-300:] or "no answer"
        raise CallFailed(f"{where}: exit {code}: {why}", usage)
    data = extract(said, schema)
    if data is None:
        raise InvalidOutput(f"{where}: the reply is not a JSON object", usage)
    data = without_nulls(data, schema)
    if problems := errors(data, schema):
        raise InvalidOutput(f"{where}: {'; '.join(problems[:5])}", usage)
    return Reply(data, usage)
