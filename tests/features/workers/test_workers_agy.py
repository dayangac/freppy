import asyncio
import json
import os
import stat
import sys

import pytest

from freppy.features.workers.agy import DENY, AgyCliWorker
from freppy.interfaces import WorkerError
from freppy.review import worker as base

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "integer"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def events(text='{"answer": 5}', *steps, **more):
    used = {"input_tokens": 50, "cache_read_tokens": 9, "output_tokens": 7, "thinking_tokens": 3}
    result = {"status": "SUCCESS", "response": text, "usage": used} | more
    found = [
        {"event": "init", "init": {"tools": ["run_command"]}},
        {"event": "step_update", "step_update": {"step_type": "agent_response"}},
        *({"event": "step_update", "step_update": s} for s in steps),
        {"event": "result", "result": result},
    ]
    return "\n".join(json.dumps(e) for e in found)


@pytest.fixture
def cli(tmp_path):
    def build(out, code=0, err=""):
        exe = tmp_path / "agy"
        exe.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
argv = sys.argv[1:]
files = {{str(p): p.read_text() for p in pathlib.Path().rglob("*") if p.is_file()}}
settings = json.load(open(argv[argv.index("--settings") + 1]))
with open({str(tmp_path / "log")!r}, "a") as f:
    f.write(json.dumps(dict(argv=argv, stdin=sys.stdin.read(), env=dict(os.environ), files=files,
                            settings=settings, cwd=os.getcwd())) + "\\n")
print({out!r})
print({err!r}, file=sys.stderr)
sys.exit({code})
""")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        return str(exe)

    build.calls = lambda: [json.loads(x) for x in (tmp_path / "log").read_text().splitlines()]
    return build


async def ask(exe, prompt="p", **more):
    return await AgyCliWorker("m", executable=exe, **more).run(prompt, SCHEMA, system="Read well.")


async def test_the_call_has_no_tools_no_files_and_no_secrets(cli, monkeypatch):
    for name in ("AWS_SECRET_ACCESS_KEY", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"):
        monkeypatch.setenv(name, "very-secret")
    reply = await ask(cli(events()), "/logout $(prompt)")
    assert reply.data == {"answer": 5}
    assert reply.usage.model_dump() == {
        "input_tokens": 59, "output_tokens": 7, "cost_usd": 0, "calls": 1, "unpriced": 1,
    }  # fmt: skip
    [call] = cli.calls()
    assert "very-secret" not in json.dumps(call)
    assert not any("$(prompt)" in a for a in call["argv"])
    said = json.loads(call["stdin"])["message"]["content"]
    assert "$(prompt)" in said and not said.startswith("/")
    assert {"--disable-slash-commands", "--no-server"} <= set(call["argv"])
    assert not any("dangerously" in a for a in call["argv"])
    rules = call["settings"]["permissions"]
    assert set(rules["deny"]) == set(DENY) and rules["allow"] == []
    assert call["settings"]["toolPermission"] == "strict"
    [(name, agent)] = call["files"].items()
    assert name.endswith(".md") and "Read well." in agent
    assert "tools: []" in agent and "inheritCustomizations: false" in agent
    assert not os.path.exists(call["cwd"])


@pytest.mark.parametrize(
    "out",
    [
        events("{}", {"step_type": "tool", "tool_name": "run_command"}),
        events("{}", {"step_type": "something_new"}),
        events(denied_actions=["command(ls)"]),
    ],
)
async def test_a_used_or_refused_tool_spoils_the_answer(cli, out):
    with pytest.raises(WorkerError, match="used a tool") as e:
        await ask(cli(out))
    assert e.value.usage.input_tokens == 59
    assert len(cli.calls()) == 1


@pytest.mark.parametrize(
    ("notice", "refused"),
    [
        ("To permit it, add command(touch) to permissions.allow", True),
        ("Tool run_command was denied in headless mode", True),
        ("MCP server notes: permission denied while opening its log", False),
        ("warning: unsandboxed(*) is ignored for this account", False),
    ],
)
async def test_a_notice_about_a_refused_tool_spoils_the_answer(cli, notice, refused):
    exe = cli(events(), err=notice)
    if not refused:
        assert (await ask(exe)).data == {"answer": 5}
        return
    with pytest.raises(WorkerError, match="used a tool") as e:
        await ask(exe)
    assert e.value.usage.input_tokens == 59


async def test_a_wrong_answer_is_asked_for_again_once(cli):
    with pytest.raises(WorkerError, match="must be integer") as e:
        await ask(cli(events('{"answer": "x"}')))
    assert e.value.usage.calls == e.value.usage.unpriced == 2
    assert "must be integer" in cli.calls()[1]["stdin"]


async def test_its_own_error_is_told_and_not_repeated(cli):
    out = events("", status="ERROR", error="quota \x1b[31mreached")
    with pytest.raises(WorkerError, match=r"quota +\[31mreached"):
        await ask(cli(out, 1))
    with pytest.raises(WorkerError, match="run agy login"):
        await ask(cli("", 1, "Error: authentication required, run agy login"))
    assert len(cli.calls()) == 2
    with pytest.raises(WorkerError, match="not installed"):
        await ask("no-such-program")


async def test_a_flood_of_output_ends_the_program(cli, monkeypatch):
    monkeypatch.setattr(base, "MAX_OUTPUT", 1000)
    with pytest.raises(WorkerError, match="wrote too much") as e:
        await ask(cli("x" * 200_000))
    assert e.value.usage.unpriced == 1


async def test_a_flood_does_not_outlive_the_time_limit(tmp_path):
    exe = tmp_path / "agy"
    exe.write_text(f"#!{sys.executable}\nwhile True:\n    print('x' * 9999)\n")
    exe.chmod(0o755)
    with pytest.raises(WorkerError, match=r"timed out|too much"):
        await asyncio.wait_for(ask(str(exe), timeout=0.6), 20)


@pytest.mark.live
@pytest.mark.skipif("FREPPY_LIVE_AGY" not in os.environ, reason="uses the account")
async def test_a_real_call():
    reply = await AgyCliWorker("gemini-4-hydrogen-low").run("What is 2 + 3?", SCHEMA)
    assert reply.data["answer"] == 5
