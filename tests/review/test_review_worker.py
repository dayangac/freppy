import asyncio
import json
import os
import stat
import time

import pytest
from pydantic import BaseModel

from freppy.interfaces import WorkerError
from freppy.review import ClaudeCliWorker, FakeWorker
from freppy.review.schema import errors
from freppy.review.worker import ask

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "integer"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def envelope(**change) -> str:
    return json.dumps(
        {
            "is_error": False,
            "subtype": "success",
            "structured_output": {"answer": 5},
            "total_cost_usd": 0.01,
            "usage": {
                "input_tokens": 2,
                "cache_creation_input_tokens": 10,
                "cache_read_input_tokens": 3,
                "output_tokens": 7,
            },
        }
        | change
    )


@pytest.fixture
def cli(tmp_path):
    """Builds a stand-in executable that records each call and runs `body`."""

    def build(body: str) -> str:
        exe = tmp_path / "fake-cli"
        exe.write_text(
            f"""#!/usr/bin/env python3
import json, os, subprocess, sys, time
log = {str(tmp_path / "calls.jsonl")!r}
entry = dict(argv=sys.argv[1:], stdin=sys.stdin.read(), cwd=os.getcwd(),
             env=sorted(os.environ), files=sorted(os.listdir()), pid=os.getpid())
with open(log, "a") as f:
    f.write(json.dumps(entry) + "\\n")
count = sum(1 for _ in open(log))
{body}
"""
        )
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        return str(exe)

    build.calls = lambda: [
        json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()
    ]
    return build


async def test_call_is_isolated_and_reports_usage(cli, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "login")
    worker = ClaudeCliWorker("some-model", executable=cli(f"print({envelope()!r})"))
    reply = await worker.run("the prompt; $(touch x)", SCHEMA, system="sys")
    assert reply.data == {"answer": 5}
    assert reply.usage.model_dump() == {
        "input_tokens": 15,
        "output_tokens": 7,
        "cost_usd": 0.01,
        "calls": 1,
        "unpriced": 0,
    }
    [call] = cli.calls()
    argv = call["argv"]
    assert call["stdin"] == "the prompt; $(touch x)"
    assert not any("the prompt" in a for a in argv)
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert {"--strict-mcp-config", "--no-session-persistence", "--restricted"} <= set(argv)
    assert "--bare" not in argv
    assert "CLAUDE_CODE_SESSION_ID" not in call["env"]
    assert "CLAUDE_CODE_OAUTH_TOKEN" in call["env"]
    assert call["files"] == []
    assert not os.path.exists(call["cwd"])


async def test_files_are_copied_and_only_reading_is_allowed(cli, tmp_path):
    source = tmp_path / "a b.txt"
    source.write_text("x")
    worker = ClaudeCliWorker("m", executable=cli(f"print({envelope()!r})"))
    await worker.run("p", SCHEMA, files=[source, source])
    [call] = cli.calls()
    assert call["files"] == ["1_a_b.txt", "a_b.txt"]
    assert call["argv"][call["argv"].index("--tools") + 1] == "Read,Grep,Glob"
    assert str(tmp_path) not in call["stdin"]


async def test_invalid_output_is_retried_once_with_the_reason(cli):
    bad = envelope(structured_output={"answer": "five"})
    worker = ClaudeCliWorker(
        "m", executable=cli(f"print({bad!r} if count == 1 else {envelope()!r})")
    )
    reply = await worker.run("p", SCHEMA)
    assert reply.data == {"answer": 5}
    assert reply.usage.calls == 2
    assert reply.usage.cost_usd == pytest.approx(0.02)
    assert "must be integer" in cli.calls()[1]["stdin"]


async def test_invalid_twice_fails_and_keeps_the_cost(cli):
    bad = envelope(structured_output=None)
    worker = ClaudeCliWorker("m", executable=cli(f"print({bad!r})"))
    with pytest.raises(WorkerError, match="no structured output") as e:
        await worker.run("p", SCHEMA)
    assert len(cli.calls()) == 2
    assert e.value.usage.cost_usd == pytest.approx(0.02)


async def test_cli_error_is_not_retried(cli):
    body = f"print({envelope(is_error=True, result='Not logged in')!r}); sys.exit(1)"
    with pytest.raises(WorkerError, match="Not logged in"):
        await ClaudeCliWorker("m", executable=cli(body)).run("p", SCHEMA)
    assert len(cli.calls()) == 1


async def test_a_reply_the_cli_could_not_parse_is_asked_for_again(cli):
    error = "The model's tool call could not be parsed (retry also failed)."
    body = f"print({envelope(is_error=True, result=error)!r}); sys.exit(1)"
    with pytest.raises(WorkerError, match="could not be parsed"):
        await ClaudeCliWorker("m", executable=cli(body)).run("p", SCHEMA)
    assert len(cli.calls()) == 2


async def test_missing_executable():
    with pytest.raises(WorkerError, match="not installed"):
        await ClaudeCliWorker("m", executable="no-such-binary").run("p", SCHEMA)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def gone(pid: int) -> bool:
    for _ in range(100):
        if not alive(pid):
            return True
        await asyncio.sleep(0.02)
    return False


HANG = """
child = subprocess.Popen(["sleep", "60"])
open(log + ".child", "w").write(str(child.pid))
open(log + ".ready", "w").close()
time.sleep(60)
"""


async def test_timeout_kills_the_process_group(cli, tmp_path):
    worker = ClaudeCliWorker("m", executable=cli(HANG), timeout=1.5)
    start = time.monotonic()
    with pytest.raises(WorkerError, match="timed out"):
        await worker.run("p", SCHEMA)
    assert time.monotonic() - start < 10
    assert await gone(cli.calls()[0]["pid"])
    assert await gone(int((tmp_path / "calls.jsonl.child").read_text()))


async def test_cancel_kills_the_process_group(cli, tmp_path):
    task = asyncio.create_task(ClaudeCliWorker("m", executable=cli(HANG)).run("p", SCHEMA))
    while not (tmp_path / "calls.jsonl.ready").exists():
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await gone(cli.calls()[0]["pid"])
    assert await gone(int((tmp_path / "calls.jsonl.child").read_text()))


async def test_fake_worker_forms():
    assert (await FakeWorker([{"answer": 1}]).run("p", SCHEMA)).data == {"answer": 1}
    by_label = FakeWorker({"a:": {"answer": 1}, "a:b": [{"answer": 2}]})
    assert (await by_label.run("p", SCHEMA, label="a:b")).data == {"answer": 2}
    assert (await by_label.run("p", SCHEMA, label="a:c")).data == {"answer": 1}
    echo = FakeWorker(lambda call: {"answer": len(call.prompt)})
    assert (await echo.run("abc", SCHEMA)).data == {"answer": 3}
    with pytest.raises(WorkerError, match="must be integer"):
        await FakeWorker([{"answer": "x"}]).run("p", SCHEMA)
    with pytest.raises(WorkerError, match="no scripted reply"):
        await FakeWorker().run("p", SCHEMA)


async def test_ask_rejects_what_the_schema_check_misses():
    class Even(BaseModel):
        n: int

    class Loose:
        async def run(self, *a, **k):
            return type("R", (), {"data": {"n": "x"}, "usage": None})

    with pytest.raises(WorkerError, match="does not match"):
        await ask(Loose(), "p", Even, system="", label="l")


def test_schema_subset():
    schema = {
        "$defs": {"K": {"enum": ["a", "b"], "type": "string"}},
        "type": "object",
        "properties": {
            "k": {"$ref": "#/$defs/K"},
            "n": {"anyOf": [{"type": "number", "maximum": 3}, {"type": "null"}]},
            "l": {"type": "array", "items": {"type": "boolean"}, "maxItems": 1},
        },
        "required": ["k"],
        "additionalProperties": False,
    }
    assert errors({"k": "a", "n": None, "l": [True]}, schema) == []
    assert len(errors({"k": "c", "n": 4, "l": [1, True], "z": 1}, schema)) == 5
    assert errors({}, schema) == ["$: missing 'k'"]
    assert errors({"k": "a", "n": True}, schema)
